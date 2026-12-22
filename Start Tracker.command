#!/bin/bash
cd "$(dirname "$0")"
open "http://localhost:8765" &
exec python3 agents/crew.py serve
