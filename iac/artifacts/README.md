# Offline Stack Artifacts

Heavy archives and binaries are excluded via root `.gitignore`.
Keep the actual files in this directory (or mirror to `nexus.solar.local`) and verify integrity with:

    cd /opt/pmi/iac/artifacts && sha256sum -c MANIFEST.sha256
