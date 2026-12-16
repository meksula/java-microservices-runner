from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

_PROP = re.compile(r"\$\{([^}]+)\}")
_JAVA_PROPS = (
    "maven.compiler.release",
    "java.version",
    "maven.compiler.source",
    "maven.compiler.target",
    "java.release",
    "jdk.version",
)


def _tag(el: ET.Element) -> str:
    return el.tag.split("}", 1)[-1] if isinstance(el.tag, str) else ""


def _child(el: ET.Element | None, name: str) -> ET.Element | None:
    if el is None:
        return None
    for c in el:
        if _tag(c) == name:
            return c
    return None


def _children(el: ET.Element | None, name: str) -> list[ET.Element]:
    if el is None:
        return []
    return [c for c in el if _tag(c) == name]


def _text(el: ET.Element | None, name: str) -> str | None:
    c = _child(el, name)
    if c is None or c.text is None:
        return None
    return c.text.strip() or None


def parse_java_major(value: str | None) -> int | None:
    if not value:
        return None
    m = re.match(r"^\s*(?:1\.)?(\d+)", value)
    return int(m.group(1)) if m else None


@dataclass(frozen=True)
class Coord:
    group_id: str | None
    artifact_id: str
    version: str | None = None

    @property
    def ga(self) -> tuple[str | None, str]:
        return (self.group_id, self.artifact_id)

    def __str__(self) -> str:
        return f"{self.group_id}:{self.artifact_id}:{self.version}"


@dataclass
class Dependency:
    group_id: str | None
    artifact_id: str
    version: str | None
    type: str = "jar"
    scope: str | None = None


@dataclass
class Pom:
    path: Path
    group_id: str | None
    artifact_id: str
    version: str | None
    packaging: str
    parent: Coord | None
    parent_relative_path: str | None
    properties: dict[str, str]
    modules: list[str]
    dependencies: list[Dependency]
    managed: list[Dependency]
    plugins: list[str]
    compiler_release: str | None
    parent_pom: "Pom | None" = field(default=None, repr=False)

    @classmethod
    def parse(cls, path: Path, link_parent: bool = True) -> "Pom":
        pom = cls.parse_text(path.read_text(encoding="utf-8", errors="replace"), path)
        if link_parent:
            pom.link_local_parent()
        return pom

    @classmethod
    def parse_text(cls, text: str, path: Path | None = None) -> "Pom":
        root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
        parent_el = _child(root, "parent")
        parent = None
        rel = None
        if parent_el is not None:
            parent = Coord(_text(parent_el, "groupId"), _text(parent_el, "artifactId") or "", _text(parent_el, "version"))
            rel_el = _child(parent_el, "relativePath")
            rel = (rel_el.text or "").strip() if rel_el is not None else "../pom.xml"
        props: dict[str, str] = {}
        props_el = _child(root, "properties")
        for p in list(props_el) if props_el is not None else []:
            if _tag(p) and p.text is not None:
                props[_tag(p)] = p.text.strip()
        build = _child(root, "build")
        plugins: list[str] = []
        compiler_release = None
        for pl in _children(_child(build, "plugins"), "plugin"):
            aid = _text(pl, "artifactId") or ""
            plugins.append(aid)
            if aid == "maven-compiler-plugin":
                conf = _child(pl, "configuration")
                compiler_release = _text(conf, "release") or _text(conf, "source") or compiler_release
        if compiler_release is None:
            for pl in _children(_child(_child(build, "pluginManagement"), "plugins"), "plugin"):
                if _text(pl, "artifactId") == "maven-compiler-plugin":
                    conf = _child(pl, "configuration")
                    compiler_release = _text(conf, "release") or _text(conf, "source")
        modules = [m.text.strip() for m in _children(_child(root, "modules"), "module") if m.text and m.text.strip()]
        for prof in _children(_child(root, "profiles"), "profile"):
            act = _child(prof, "activation")
            if act is not None and _text(act, "activeByDefault") == "true":
                modules += [m.text.strip() for m in _children(_child(prof, "modules"), "module") if m.text]
        return cls(
            path=path or Path("pom.xml"),
            group_id=_text(root, "groupId"),
            artifact_id=_text(root, "artifactId") or "",
            version=_text(root, "version"),
            packaging=_text(root, "packaging") or "jar",
            parent=parent,
            parent_relative_path=rel,
            properties=props,
            modules=modules,
            dependencies=_deps(_child(root, "dependencies")),
            managed=_deps(_child(_child(root, "dependencyManagement"), "dependencies")),
            plugins=plugins,
            compiler_release=compiler_release,
        )

    def link_local_parent(self) -> None:
        if self.parent is None or not self.parent_relative_path or self.path is None:
            return
        cand = (self.path.parent / self.parent_relative_path)
        if cand.is_dir():
            cand = cand / "pom.xml"
        try:
            if cand.is_file() and cand.resolve() != self.path.resolve():
                p = Pom.parse(cand, link_parent=True)
                if p.artifact_id == self.parent.artifact_id:
                    self.parent_pom = p
        except (ET.ParseError, OSError):
            pass

    @property
    def dir(self) -> Path:
        return self.path.parent

    @property
    def effective_group_id(self) -> str | None:
        return self.group_id or (self.parent.group_id if self.parent else None)

    @property
    def effective_version(self) -> str | None:
        v = self.version or (self.parent.version if self.parent else None)
        return self.resolve(v) if v else v

    @property
    def coord(self) -> Coord:
        return Coord(self.effective_group_id, self.artifact_id, self.effective_version)

    def chain(self):
        p: Pom | None = self
        seen = 0
        while p is not None and seen < 20:
            yield p
            p = p.parent_pom
            seen += 1

    def prop(self, name: str) -> str | None:
        if name in ("project.version", "pom.version", "version"):
            return self.version or (self.parent.version if self.parent else None)
        if name in ("project.groupId", "pom.groupId"):
            return self.effective_group_id
        if name in ("project.artifactId",):
            return self.artifact_id
        if name == "project.parent.version":
            return self.parent.version if self.parent else None
        for p in self.chain():
            if name in p.properties:
                return p.properties[name]
        return None

    def resolve(self, value: str | None) -> str | None:
        if value is None:
            return None
        for _ in range(10):
            if "${" not in value:
                break
            new = _PROP.sub(lambda m: self.prop(m.group(1)) or m.group(0), value)
            if new == value:
                break
            value = new
        return value

    def java_version(self) -> int | None:
        for p in self.chain():
            if p.compiler_release:
                v = parse_java_major(self.resolve(p.compiler_release))
                if v:
                    return v
            for name in _JAVA_PROPS:
                if name in p.properties:
                    v = parse_java_major(self.resolve(p.properties[name]))
                    if v:
                        return v
        return None

    def managed_version(self, group_id: str | None, artifact_id: str) -> str | None:
        for p in self.chain():
            for d in p.managed:
                if d.artifact_id == artifact_id and (d.group_id == group_id or self.resolve(d.group_id) == group_id):
                    return d.version
        return None

    def resolved_dependencies(self) -> list[Coord]:
        out: list[Coord] = []
        for p in self.chain():
            for d in p.dependencies:
                g = self.resolve(d.group_id)
                v = d.version or self.managed_version(g, d.artifact_id)
                out.append(Coord(g, d.artifact_id, self.resolve(v)))
        return out

    def has_plugin(self, artifact_id: str) -> bool:
        return artifact_id in self.plugins


def _deps(el: ET.Element | None) -> list[Dependency]:
    out = []
    for d in _children(el, "dependency"):
        aid = _text(d, "artifactId")
        if not aid:
            continue
        out.append(Dependency(_text(d, "groupId"), aid, _text(d, "version"), _text(d, "type") or "jar", _text(d, "scope")))
    return out
