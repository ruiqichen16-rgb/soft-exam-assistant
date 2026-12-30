#!/bin/bash
cd "$(dirname "$0")"
docker compose up --build -d
sleep 3
open "http://localhost:6080/vnc.html?autoconnect=true&resize=scale"
