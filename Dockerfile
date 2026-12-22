# Spool Center – a modern CUPS print server with a web interface
#
# One container: CUPS (printing for clients), avahi (Bonjour/AirPrint), the web
# interface and – only with redundancy switched on – keepalived for the floating
# address. CUPS is administered only through its local socket.

ARG BASE_IMAGE=debian:trixie-slim
FROM ${BASE_IMAGE}

ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 # Security fixes newer than the base image (e.g. from trixie-security)
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends \
        cups cups-client cups-filters cups-ipp-utils \
        printer-driver-hpcups \
        ghostscript poppler-utils fonts-dejavu-core \
        avahi-daemon dbus libnss-mdns \
        keepalived iproute2 iputils-arping \
        python3 python3-venv \
        # Active Directory with Kerberos (signed and sealed, no certificate needed): kinit, ldapsearch
        krb5-user ldap-utils libsasl2-modules-gssapi-mit \
        ca-certificates openssl tzdata \
 && rm -rf /var/lib/apt/lists/* \
 # The ssl-cert package ships the same "snakeoil" key pair in every image; nothing here uses it
 # (CUPS creates its own certificate under /data/cups)
 && rm -f /etc/ssl/private/ssl-cert-snakeoil.key /etc/ssl/certs/ssl-cert-snakeoil.pem \
 # Spool Center keeps its own CUPS configuration under /data/cups
 && rm -f /etc/cups/cupsd.conf /etc/cups/cups-files.conf \
 # Host names of clients: Bonjour (.local) also for link-local IPv6 addresses (Macs, iPhones)
 && sed -i 's/^hosts:.*/hosts:          files mdns_minimal [NOTFOUND=return] dns/' /etc/nsswitch.conf \
 # Avahi: announce services only, reveal nothing about the host
 && sed -i -e 's/^#\?publish-workstation=.*/publish-workstation=no/' \
           -e 's/^#\?publish-hinfo=.*/publish-hinfo=no/' /etc/avahi/avahi-daemon.conf \
 && useradd --system --user-group --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin --groups lpadmin spool

COPY requirements.txt /opt/spoolcenter/requirements.txt
RUN python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir --upgrade pip \
 && /opt/venv/bin/pip install --no-cache-dir -r /opt/spoolcenter/requirements.txt \
 # pip is not needed at run time; it vendors pkg_resources from setuptools 70.3.0 and lists it in
 # its SBOM, which scanners report as CVE-2025-47273
 && /opt/venv/bin/python -m pip uninstall -y pip

COPY app /opt/spoolcenter/app
COPY docker /opt/spoolcenter/docker
RUN chmod 0755 /opt/spoolcenter/docker/entrypoint.sh /opt/spoolcenter/docker/cluster-notify.sh \
        /opt/spoolcenter/docker/cluster-check.sh /opt/spoolcenter/docker/spoolcenter-diagnose \
        /opt/spoolcenter/docker/spoolcenter-config-check \
 && ln -s /opt/spoolcenter/docker/spoolcenter-diagnose /usr/local/bin/spoolcenter-diagnose \
 && ln -s /opt/spoolcenter/docker/spoolcenter-config-check /usr/local/bin/spoolcenter-config-check \
 && /opt/venv/bin/python -m compileall -q /opt/spoolcenter/app

# Version and build name, set by the release / security update workflows ("dev" for local builds)
ARG VERSION=dev
ENV PATH="/opt/venv/bin:${PATH}" \
    SPOOLCENTER_VERSION=${VERSION} \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Etc/UTC

LABEL org.opencontainers.image.title="Spool Center" \
      org.opencontainers.image.description="Modern CUPS print server with a web interface" \
      org.opencontainers.image.source="https://github.com/soleil0815/spoolcenter" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later" \
      org.opencontainers.image.version="${VERSION}"

VOLUME ["/data"]
EXPOSE 631 8631

HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
  CMD /opt/spoolcenter/docker/cluster-check.sh "${WEB_PORT:-8631}" || exit 1

ENTRYPOINT ["/opt/spoolcenter/docker/entrypoint.sh"]
