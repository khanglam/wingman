#!/bin/sh
# Q1: can Ollama 0.40.13 pull and run qwen4:35b-a3b-q4_K_M? No upgrade, reinstall or reconfiguration.
# 1. the pull as the handoff gives it; 2. the same through the API (exact error text);
# 3. the registry's manifest and config blob, read directly (what the tag is, how big, which Ollama it requires).
ollama --version
ollama pull qwen4:35b-a3b-q4_K_M
curl -s http://127.0.0.1:11434/api/pull -d '{"model":"qwen4:35b-a3b-q4_K_M","stream":false}'; echo
R=https://registry.ollama.ai/v2/library/qwen4
curl -s -H "Accept: application/vnd.docker.distribution.manifest.v2+json" $R/manifests/35b-a3b-q4_K_M; echo
curl -sL $R/blobs/sha256:8115ca07fd44ac710963c7365d61228472817ef81fc0676258218c05ec44eab3; echo
