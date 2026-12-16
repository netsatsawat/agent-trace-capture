#!/bin/sh
# Test-only CA and a server certificate for the vendor hostnames the sink answers for. Both live only in this image.
set -e
mkdir -p /certs && cd /certs
SAN=$(awk '{printf "%sDNS:%s", (NR>1?",":""), $1}' /build/hosts.txt)
openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.pem -days 90 -subj "/CN=agent-trace-capture test CA" \
  -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
  -addext "subjectKeyIdentifier=hash"
openssl req -newkey rsa:2048 -nodes -keyout leaf.key -out leaf.csr -subj "/CN=agent-trace-capture sink"
printf "subjectAltName=%s\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n" "$SAN" > ext.cnf
openssl x509 -req -in leaf.csr -CA ca.pem -CAkey ca.key -CAcreateserial -out leaf.pem -days 90 -extfile ext.cnf
cp ca.pem /usr/local/share/ca-certificates/agent-trace-capture-ca.crt
update-ca-certificates
