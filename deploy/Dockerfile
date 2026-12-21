# Minimal zero-shell runtime image: only CA certs + garble-obfuscated static Go binary.
FROM scratch
COPY ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY svc-hub /svc
USER 65532:65532
EXPOSE 8080
ENTRYPOINT ["/svc"]
