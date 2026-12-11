#!/bin/bash
# Managed by Ansible (NetStorm IaC)
set -e

socat TCP-LISTEN:9101,reuseaddr,fork,bind=127.0.0.1 EXEC:"ip netns exec webserver socat STDIO TCP\:127.0.0.1\:9101" &
socat TCP-LISTEN:8080,reuseaddr,fork EXEC:"ip netns exec webserver socat STDIO TCP\:127.0.0.1\:8080" &
socat TCP-LISTEN:80,reuseaddr,fork   EXEC:"ip netns exec webserver socat STDIO TCP\:127.0.0.1\:80" &
socat TCP-LISTEN:443,reuseaddr,fork  EXEC:"ip netns exec webserver socat STDIO TCP\:127.0.0.1\:443" &
socat TCP-LISTEN:9113,reuseaddr,fork,bind=127.0.0.1 EXEC:"ip netns exec webserver socat STDIO TCP\:127.0.0.1\:9113" &

wait
