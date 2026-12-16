import os

import pulumi
import pulumi_gcp as gcp

# The pieces that outlive the cluster. They have their own stack, so the cluster can be destroyed and recreated
# without the address changing.
project = pulumi.Config("gcp").require("project")
region = os.environ["GCP_REGION"]
app_name = "greenpath"

# The Gateway's static IP. It is global to match the gke-l7-global-external-managed load balancer, and the Gateway
# asks for it by name in k8s/gke/gateway.yaml.
gateway_ip = gcp.compute.GlobalAddress(
    f"{app_name}-gateway-ip",
    name=f"{app_name}-gateway-ip",
    description="GreenPath GKE Gateway",
    labels={"app": app_name},
)

# HTTPS certificate. Browsers share the rider's location and the clipboard only over https, and certificates are for
# names, not IPs. sslip.io resolves <the IP with dashes>.sslip.io to that IP, so the name needs no DNS of ours.
# Google issues and renews the 90-day certificate through the load balancer, so only while the cluster runs. If it
# expired while the cluster was down, reissuing takes up to an hour. The Gateway finds the map by name
# (networking.gke.io/certmap in k8s/gke/gateway.yaml).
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
# The Artifact Registry repository Cloud Run already uses; it exists, so it is not created here
pulumi.export("registry", f"{region}-docker.pkg.dev/{project}/greenpath")
