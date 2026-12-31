FROM ghcr.io/opentofu/opentofu:1.13.14-minimal AS tofu

FROM ubuntu:26.04
RUN apt-get update \
  && apt-get install -y --no-install-recommends ca-certificates curl git jq \
  && rm -rf /var/lib/apt/lists/* \
  && useradd --create-home --uid 10001 kac \
  && install -d -o kac -g kac /work
COPY --from=tofu /usr/local/bin/tofu /usr/local/bin/tofu
COPY --chmod=755 kac.sh /usr/local/bin/kac
USER kac
WORKDIR /work
ENTRYPOINT ["kac"]
CMD ["watch"]
