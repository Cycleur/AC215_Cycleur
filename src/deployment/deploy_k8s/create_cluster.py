import pulumi_gcp as gcp
from pulumi import ResourceOptions

machine_disk_size = 50

# Three node pools of fixed size (no autoscaling, so the bill is known):
#   web:    the frontend, RAG and Chroma (they mostly wait on the network, so a few small nodes do)
#   api:    the API pods (k8s/base/api-service.yaml). A route search keeps one CPU busy for seconds (one process, so
#           one route at a time per pod), so the number of pods is the number of routes planned at once: 8 nodes of
#           8 CPUs hold 56 pods (7 each), for an event of a hundred people or more (about 3.1 USD an hour for these
#           nodes; 2 nodes and 14 pods are enough for a class demo). N2, not E2: the project's E2 quota (24 CPUs) is
#           nearly used by the other pools.
#   model:  one model-service pod (k8s/base/model-service.yaml asks for 3 of the 4 CPUs). The GKE deployment serves
#           precomputed scores only (the frontend hides live scores, LIVE_SCORES=off), so one pod is kept for the
#           structure, not for speed.
# api and model are tainted (pool=<name>), so only the pods that tolerate it run there and always find room.
# Quotas (us-central1, December 2026): E2 10 of 24 CPUs, N2 64 of 200, all CPUs 74 of 200, 12 nodes of 24, boot disks
# 600 of 1000 GB of SSD quota (pd-balanced, 50 GB a node). The private nodes take no public IP.
NODE_POOLS = [
    dict(name="web", nodes=3, machine="e2-standard-2", taint=False),
    dict(name="api", nodes=8, machine="n2-standard-8", taint=True),  # 7 API pods a node: replicas 56 in k8s/base/api-service.yaml
    dict(name="model", nodes=1, machine="e2-standard-4", taint=True),
]

# Workload Identity: each Kubernetes ServiceAccount (in namespace greenpath, k8s/base/) acts as the Google
# service account its Cloud Run service already uses, so the pods reach Vertex AI and Cloud Storage with no key file
ksa_namespace = "greenpath"
WORKLOAD_IDENTITY = {
    "api-service": "greenpath-api-service",  # Gemini, and the bucket
    "model-service": "greenpath-model-service",  # the aerial tiles in the bucket
    "rag-service": "greenpath-rag-service",  # Gemini, for RAG answers
    "vector-db": "greenpath-rag-service",  # the knowledge archive in the RAG bucket
}


def create_cluster(project, zone, network, subnet, app_name):
    # Create a zonal GKE cluster (one control plane, covered by GKE's free tier) with private nodes,
    # Workload Identity (for Vertex AI and Cloud Storage without key files), the Gateway API, and no
    # default node pool. The nodes run as the project's default Compute Engine service account.
    cluster = gcp.container.Cluster(
        f"{app_name}-cluster",
        name=f"{app_name}-cluster",
        description="GreenPath GKE cluster",
        location=zone,
        deletion_protection=False,
        network=network.name,
        subnetwork=subnet.name,
        networking_mode="VPC_NATIVE",
        ip_allocation_policy={},  # let GKE create the pod and service ranges
        remove_default_node_pool=True,  # Remove default pool to use the node pools below
        initial_node_count=1,
        release_channel={"channel": "REGULAR"},
        private_cluster_config={
            "enable_private_nodes": True,  # Nodes use private IPs only
            "enable_private_endpoint": False,  # Control plane reachable from the deployment shell
            "master_ipv4_cidr_block": "172.16.0.0/28",  # CIDR for GKE control plane
        },
        workload_identity_config={"workload_pool": f"{project}.svc.id.goog"},
        gateway_api_config={"channel": "CHANNEL_STANDARD"},  # GatewayClasses for the Gateway/HTTPRoute
        resource_labels={"app": app_name},
    )

    # Create the node pools: fixed size, auto-repair, standard GCP service permissions
    node_pools = []
    for pool in NODE_POOLS:
        node_pools.append(
            gcp.container.NodePool(
                f"{app_name}-{pool['name']}-pool",
                name=f"{app_name}-{pool['name']}-pool",
                cluster=cluster.name,
                location=zone,
                node_count=pool["nodes"],
                node_config=gcp.container.NodePoolNodeConfigArgs(
                    machine_type=pool["machine"],
                    image_type="cos_containerd",  # Container-Optimized OS with containerd runtime
                    disk_size_gb=machine_disk_size,
                    workload_metadata_config={"mode": "GKE_METADATA"},  # Workload Identity on these nodes
                    oauth_scopes=["https://www.googleapis.com/auth/cloud-platform"],  # IAM decides, not scopes
                    labels={"app": app_name, "pool": pool["name"]},  # pods pick a pool by this label
                    taints=[{"key": "pool", "value": pool["name"], "effect": "NO_SCHEDULE"}] if pool["taint"] else None,
                ),
                management=gcp.container.NodePoolManagementArgs(auto_repair=True, auto_upgrade=True),
                opts=ResourceOptions(depends_on=[cluster]),
            )
        )

    # Workload Identity: pods running as each Kubernetes ServiceAccount act as its Google service account
    for ksa_name, gsa_name in WORKLOAD_IDENTITY.items():
        gcp.serviceaccount.IAMMember(
            f"{app_name}-workload-identity-{ksa_name}",
            service_account_id=f"projects/{project}/serviceAccounts/{gsa_name}@{project}.iam.gserviceaccount.com",
            role="roles/iam.workloadIdentityUser",
            member=f"serviceAccount:{project}.svc.id.goog[{ksa_namespace}/{ksa_name}]",
            opts=ResourceOptions(depends_on=[cluster]),  # the identity pool exists once the cluster does
        )

    return cluster, node_pools
