import os

import pulumi
import pulumi_gcp as gcp

# The pieces that outlive the cluster. They live in their own stack, so the cluster can be destroyed
# and recreated without the address changing.
project = pulumi.Config("gcp").require("project")
region = os.environ["GCP_REGION"]
app_name = "greenpath"

# The Gateway's IP. Global, because the gke-l7-global-external-managed load balancer is; the Gateway
# asks for it by name (k8s/gke/gateway.yaml: spec.addresses, NamedAddress greenpath-gateway-ip).
gateway_ip = gcp.compute.GlobalAddress(
    f"{app_name}-gateway-ip",
    name=f"{app_name}-gateway-ip",
    description="GreenPath GKE Gateway",
    labels={"app": app_name},
)

# HTTPS. Browsers give a page the rider's location (and the clipboard) only over https, and a certificate is issued for
# a name, not for an IP. sslip.io answers <the IP with dashes>.sslip.io with that IP, so the name needs no DNS of ours and
# lasts as long as the IP. Google issues the certificate and renews it (it lasts 90 days) by answering for the name on
# the load balancer (load balancer authorization): so only while the cluster runs. If it has expired when the cluster
# comes back, Google issues it again, which takes up to an hour. Kept here with the IP, so it outlives the cluster; the
# Gateway asks for the map by name (k8s/gke/gateway.yaml: networking.gke.io/certmap).
certificate_manager = gcp.projects.Service(
    "certificatemanager-api",
    service="certificatemanager.googleapis.com",
    disable_on_destroy=False,
)
app_host = gateway_ip.address.apply(lambda ip: f"{ip.replace('.', '-')}.sslip.io")
certificate = gcp.certificatemanager.Certificate(
    f"{app_name}-cert",
    name=f"{app_name}-cert",
    description="GreenPath GKE Gateway",
    managed=gcp.certificatemanager.CertificateManagedArgs(domains=[app_host]),
    labels={"app": app_name},
    opts=pulumi.ResourceOptions(depends_on=[certificate_manager]),
)
certificate_map = gcp.certificatemanager.CertificateMap(
    f"{app_name}-certmap",
    name=f"{app_name}-certmap",
    description="GreenPath GKE Gateway",
    labels={"app": app_name},
    opts=pulumi.ResourceOptions(depends_on=[certificate_manager]),
)
gcp.certificatemanager.CertificateMapEntry(
    f"{app_name}-certmap-entry",
    name=f"{app_name}-certmap-entry",
    map=certificate_map.name,
    hostname=app_host,
    certificates=[certificate.id],
    labels={"app": app_name},
)

# Export values
pulumi.export("gateway_ip", gateway_ip.address)
pulumi.export("gateway_ip_name", gateway_ip.name)
pulumi.export("app_host", app_host)
pulumi.export("certificate_name", certificate.name)
pulumi.export("certificate_map", certificate_map.name)
# Where the images go: the Artifact Registry repository Cloud Run already uses (it exists, so not created here)
pulumi.export("registry", f"{region}-docker.pkg.dev/{project}/greenpath")
