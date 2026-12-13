FROM busybox:1.37.0-musl AS utilities
FROM bkimminich/juice-shop:v20.5.0

USER root
COPY --from=utilities /bin/busybox /bin/busybox
RUN ["/bin/busybox", "--install", "-s", "/bin"]
USER 65532
