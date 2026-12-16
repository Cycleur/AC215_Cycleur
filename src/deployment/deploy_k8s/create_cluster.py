import pulumi_gcp as gcp
from pulumi import ResourceOptions

machine_disk_size = 50

# Three node pools. web and model have a fixed size; api grows and shrinks with its pods (cluster autoscaler,
# max_nodes caps the bill). api and model are tainted (pool=<name>), so only the pods that tolerate it run there and
# they always find room. The private nodes take no public IP.
# Quotas in us-central1, December 2026: E2 10 of 24 CPUs, N2 64 of 200, all CPUs 74 of 200, 12 of 24 nodes, and boot
# disks 600 of 1000 GB of SSD quota (pd-balanced, 50 GB a node).
NODE_POOLS = [
    # The frontend, RAG and Chroma mostly wait on the network, so a few small nodes do.
    dict(name="web", nodes=3, machine="e2-standard-2", taint=False),
    # A route search keeps one CPU busy for seconds and a pod plans one route at a time, so the pod count is the number
    # of routes planned at once. 7 pods fit a node, so the HPA's 7 to 56 pods (k8s/base/autoscaling.yaml) match 1 to 8
    # nodes. Idle, one node runs (about 0.4 USD an hour); 8 nodes serve an event of a hundred people or more, at about
    # 3.1 USD an hour. N2 because the other pools nearly use up the 24-CPU E2 quota.
    dict(name="api", nodes=1, max_nodes=8, machine="n2-standard-8", taint=True),
    # One model-service pod using 3 of the 4 CPUs. GKE serves precomputed scores only (LIVE_SCORES=off), so the pod is
    # there for the structure, not for speed.
    dict(name="model", nodes=1, machine="e2-standard-4", taint=True),
]

# Workload Identity: each Kubernetes ServiceAccount in namespace greenpath acts as the Google service account its
# Cloud Run service already uses, so the pods reach Vertex AI and Cloud Storage with no key file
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

    # Create the node pools: auto-repair, standard GCP service permissions. A pool with max_nodes autoscales from
    # `nodes`; the autoscaler then owns node_count, so Pulumi ignores its changes instead of resetting it.
    node_pools = []
    for pool in NODE_POOLS:
        node_pools.append(
            gcp.container.NodePool(
                f"{app_name}-{pool['name']}-pool",
                name=f"{app_name}-{pool['name']}-pool",
                cluster=cluster.name,
                location=zone,
                node_count=pool["nodes"],
                autoscaling={"min_node_count": pool["nodes"], "max_node_count": pool["max_nodes"]} if "max_nodes" in pool else None,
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
                opts=ResourceOptions(depends_on=[cluster], ignore_changes=["node_count"] if "max_nodes" in pool else None),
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
