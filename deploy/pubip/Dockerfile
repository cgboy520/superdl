# Node address agent of public IPs: holds a node's bind addresses on a dummy device, guards them
# with nftables and announces them on the uplink. Contract: deploy/pubip/README.md.
FROM alpine:3.24@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf

RUN apk add --no-cache iproute2 nftables python3 tini

COPY agent/pubip_agent /usr/lib/pubip/pubip_agent
RUN python3 -m compileall -q /usr/lib/pubip \
    && python3 -c "import sys; sys.path.insert(0, '/usr/lib/pubip'); import pubip_agent.__main__"

ENV PYTHONPATH=/usr/lib/pubip \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

ENTRYPOINT ["/sbin/tini", "--", "python3", "-m", "pubip_agent"]
