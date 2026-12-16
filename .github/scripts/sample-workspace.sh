#!/usr/bin/env bash
# Tworzy przykładowy katalog: serwis Spring Boot zależny od biblioteki, której jara nie ma w ~/.m2.
set -euo pipefail
WS="$1"
rm -rf "$WS"; mkdir -p "$WS"; cd "$WS"
mkdir -p commons/src/main/java/pl/x/commons orders/src/main/java/pl/x/orders orders/src/main/resources
cat > commons/pom.xml <<'X'
<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>
<groupId>pl.x</groupId><artifactId>commons</artifactId><version>1.0.0</version>
<properties><maven.compiler.release>21</maven.compiler.release></properties></project>
X
echo 'package pl.x.commons; public class Greeting { public static String hi(){ return "hi"; } }' > commons/src/main/java/pl/x/commons/Greeting.java
(cd commons && git init -q && git add . && git -c user.email=ci@x -c user.name=ci commit -qm init && git tag 1.0.0 \
  && sed -i.bak 's/1.0.0/1.1.0-SNAPSHOT/' pom.xml && rm pom.xml.bak && git -c user.email=ci@x -c user.name=ci commit -qam bump)
cat > orders/pom.xml <<'X'
<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>
<parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId><version>3.4.1</version><relativePath/></parent>
<groupId>pl.x</groupId><artifactId>orders</artifactId><version>1.0</version>
<properties><java.version>21</java.version></properties>
<dependencies>
<dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-web</artifactId></dependency>
<dependency><groupId>pl.x</groupId><artifactId>commons</artifactId><version>1.0.0</version></dependency>
</dependencies>
<build><plugins><plugin><groupId>org.springframework.boot</groupId><artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins></build></project>
X
cat > orders/src/main/java/pl/x/orders/App.java <<'X'
package pl.x.orders;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
@SpringBootApplication public class App { public static void main(String[] a){ System.out.println(pl.x.commons.Greeting.hi()); SpringApplication.run(App.class, a);} }
X
echo "server.port=18081" > orders/src/main/resources/application.properties
cp -R orders payments
sed -i.bak 's/<artifactId>orders</<artifactId>payments</; s/<java.version>21</<java.version>17</' payments/pom.xml && rm payments/pom.xml.bak
echo "server.port=18082" > payments/src/main/resources/application.properties
