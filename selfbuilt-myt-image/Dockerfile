ARG BASE_IMAGE=docker.m.daocloud.io/redroid/redroid:14.0.0_64only-latest

FROM ${BASE_IMAGE} AS base

FROM ${BASE_IMAGE}
ARG MYT_IMAGE_DATE=selfbuilt
ARG MYT_IMAGE_M=Q14
ARG MYT_MASK_CPUFREQ=0
LABEL d="${MYT_IMAGE_DATE}" m="${MYT_IMAGE_M}" v="3"

COPY --from=base /init /init.redroid
COPY build/init-wrapper /init
COPY build/myt-agent /usr/local/bin/myt-agent
COPY rootfs/usr/local/bin/myt-agent-shell /usr/local/bin/myt-agent-shell
COPY rootfs/usr/local/bin/myt-redroid-entrypoint /usr/local/bin/myt-redroid-entrypoint

ENV MYT_AGENT_ADDR=0.0.0.0:9082
ENV MYT_AGENT_STATE_DIR=/data/local/tmp/myt-agent-state
ENV MYT_AGENT_BIN=/usr/local/bin/myt-agent
ENV MYT_MASK_CPUFREQ=${MYT_MASK_CPUFREQ}

EXPOSE 5555 9082 9083 10000 10006 10007 10008

ENTRYPOINT ["/init"]
