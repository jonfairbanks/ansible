# K3s Cluster Setup

`k3s.yaml` installs a single K3s master and joins one or more worker nodes.
It requires one host in the `k3s_master` group and any number of hosts in the
`k3s_workers` group.

## Prepare the inventory

The repository uses the top-level local inventory. From the repository root,
copy the safe template:

```sh
cp inventory/hosts.example.ini inventory/hosts.ini
```

Replace the example addresses, set the SSH user as appropriate, define the
`k3s_master` and `k3s_workers` roles, and keep `k3s_server_url` pointed at the
server's reachable Kubernetes API address. The local inventory is ignored by
Git. The host running Ansible must be able to reach every node over SSH, and
worker nodes must be able to reach the server on TCP port 6443.

## Cluster Token

On first installation, the playbook generates a random K3s token and K3s
persists its authoritative node token at
`/var/lib/rancher/k3s/server/node-token` on the server. The token is never
written to the controller inventory or documentation.

When adding a worker later, add it to the local `k3s_workers` inventory group and
rerun `k3s.yaml`. The playbook reads the server token in memory and uses it to
join the new worker.

## Kubeconfig Output

The K3s server writes its admin kubeconfig to `/etc/rancher/k3s/k3s.yaml` with
mode `0600`. After the master API is ready, `k3s.yaml` copies that kubeconfig to
`~/.kube/config` on the Ansible controller. It replaces the master loopback
endpoint with `k3s_server_url`, retains mode `0600`, and creates a backup before
overwriting an existing config.

The exported file grants cluster-admin access. Keep it private and use it with:

```sh
kubectl get nodes
```

## Traefik Service Aliases

The Ansible-managed K3s `HelmChartConfig` enables ExternalName backends for
standard Ingress resources. This lets app-local ingresses use a Service alias
for the shared KEDA HTTP interceptor. The interceptor still handles cold
requests and wakes the backend. Cross-namespace CRD access stays disabled.

Roll out this prerequisite before moving the app ingresses in `cluster-state`.
The `traefik-config` tag updates only the packaged Traefik config, waits for
the alias-support argument, and checks the DaemonSet rollout. It preserves
DaemonSet mode, resource requests, and the Local traffic policy.

```sh
ansible-playbook k3s/k3s.yaml --limit k3s_master --tags traefik-config --check --diff
ansible-playbook k3s/k3s.yaml --limit k3s_master --tags traefik-config
```

K3s and Helm reconcile the host manifest; Argo CD must not also manage the
same `HelmChartConfig`.

## `k3s.yaml`

```sh
ansible-playbook k3s/k3s.yaml
```

### Version pinning and upgrades

The server and every worker use the exact release in `k3s/versions.yaml`:

```yaml
k3s_version: v1.36.8+k3s1
```

The playbook passes this value to the official installer as
`INSTALL_K3S_VERSION`, verifies the installed binary afterward, and only reruns
the installer when a node does not match the pin. To upgrade, review the K3s
release notes and Kubernetes version-skew requirements, change this single
value in a pull request, and then run the playbook after it merges. The server
is reconciled first; workers are upgraded and verified Ready one at a time.

After an agent joins, the playbook applies the standard
`node-role.kubernetes.io/worker` label so `kubectl get nodes` displays its
`worker` role. By default, it uses the worker's system hostname. Set
`k3s_node_name` for a worker when its Kubernetes node name differs.

The playbook also configures the bundled Traefik controller as a DaemonSet and
uses `externalTrafficPolicy: Local`. This preserves client source addresses for
Ingress workloads while ensuring every K3s node receiving ServiceLB traffic has
a local Traefik endpoint.

To label existing workers without rerunning installation tasks:

```sh
ansible-playbook k3s/k3s.yaml --tags node-labels
```

### Optional Kubelet Resource Settings

Set `k3s_kubelet_args` in inventory host or group variables to pass native
kubelet arguments through the existing server/agent configuration. Choose
reservations from measurements of your own nodes. The playbook supplies only
the memory safety eviction cutoff described below.
Replace the placeholders below before use:

```yaml
k3s_kubelet_args:
  - "system-reserved=cpu=<cpu>,memory=<memory>"
  - "kube-reserved=cpu=<cpu>,memory=<memory>"
```

The list also accepts `eviction-hard=...`. Specify the complete set of eviction
thresholds you intend to retain; omitted thresholds can be reset to zero.
See [Kubernetes node reservations](https://kubernetes.io/docs/tasks/administer-cluster/reserve-compute-resources/)
for sizing and eviction behavior, and [K3s configuration](https://docs.k3s.io/installation/configuration#kubelet-configuration-files)
for supported options and precedence. Avoid also setting `--kubelet-arg` in the
service command line, which overrides the list in the configuration file.

Run the existing playbook with `--limit <inventory-host>` on a representative
node first. This runs its normal configuration and version reconciliation tasks.
Check the effective kubelet configuration, node allocatable resources, and
workload behavior before applying it more broadly. Configuration changes use
the existing K3s restart handlers and serial execution. Leaving the variable
unset uses the default memory safety cutoff. Setting it to `[]` removes managed
arguments. An explicit list replaces the default map,
so retain all eviction thresholds you need when adding reservations.

### Memory Safety Cutoff

Both server and worker plays load `memory-safety.yaml` by default. It sets a
hard eviction threshold at 100Mi of kubelet `memory.available`, retaining the
existing K3s disk thresholds at 5%. It adds no CPU or memory reservations and
sets no host service limits. Scheduler memory allocatable falls by 100Mi.
Below the threshold, the kubelet can immediately evict pods; this does not
guarantee protection from a rapid OOM. Normal playbook runs retain this policy.
Inventory or extra-variable `k3s_kubelet_args` still overrides the default list.

The cutoff was first tested on worker `k3`. The `kubelet-config` tag reconciles
only configuration and readiness checks, using the existing restart handler.
It skips installation, node labels, Traefik changes, and kubeconfig export.
Apply one node at a time, checking workers before the sole control-plane node:

```shell
ansible-playbook k3s/k3s.yaml --limit k1 --tags kubelet-config
```

Before applying, verify that the existing configuration has no unrelated
settings and service arguments do not override kubelet settings. Check that
systemd uses `KillMode=process` and has no `ExecStop` command that stops pods.
Config copies back up the root-only file. Rollback restores that exact backup
and restarts only the affected K3s service. Do not drain nodes or run
`k3s-killall.sh`. Restarting the sole server briefly interrupts its API.
API-dependent controllers can restart during that interruption. The process
restart preserves pod objects but does not guarantee every container remains
running. Verify container restart counts after recovery.

Verify effective kubelet configuration, the 100Mi allocatable deduction, node
Ready and pressure conditions, pod UIDs and restart counts, Vault readiness,
and Longhorn health after each restart. Repeat the tagged command to check
idempotence. No forced low-memory test is required. The original
`worker-memory-safety.yaml` remains compatible with the trial command; it is no
longer needed for ordinary runs to retain the cutoff.



### Unused-Image Garbage Collection

Both server and worker plays write a kubelet drop-in at
`/var/lib/rancher/k3s/agent/etc/kubelet.conf.d/10-image-gc.conf`:

```yaml
apiVersion: kubelet.config.k8s.io/v1beta1
kind: KubeletConfiguration
imageGCHighThresholdPercent: 70
imageGCLowThresholdPercent: 65
imageMaximumGCAge: 168h
```

Kubelet checks unused images every five minutes. Above 70% usage on the image
filesystem, it removes the oldest unused images and tries to reach 65%. This
starts cleanup earlier than the default 85%/80% thresholds. It can remove unused
images before seven days under pressure; the seven-day cutoff also cleans up
unused images below the usage threshold. Kubelet restarts reset age tracking,
so age-based cleanup waits another seven days after a restart.

Running-container images and runtime-pinned images remain protected. The
default two-minute minimum image age and pod eviction settings stay unchanged.
This policy removes image cache only. It does not delete PVC data, Longhorn
replicas, snapshots, or model files. A later workload start may need to pull an
image again. If other data fills the shared filesystem or too few unused images
remain, image cleanup cannot guarantee the 65% target. Use kubelet imagefs
available/capacity metrics to assess this policy, rather than image-cache bytes
alone. Do not add external `ctr` or `crictl` pruning jobs.

The drop-in uses [K3s kubelet configuration files](https://docs.k3s.io/installation/configuration#kubelet-configuration-files),
supported from K3s 1.32. The repository pins K3s 1.36.8.
See [Kubernetes image garbage collection](https://kubernetes.io/docs/concepts/architecture/garbage-collection/#container-image-lifecycle)
for retention behavior.

After the PR merges, use the existing `kubelet-config` procedure above to apply
one worker at a time, then the server. Changes notify the existing service
restart handler; unchanged files do not trigger a restart. Verify
`imageGCHighThresholdPercent` is `70`, `imageGCLowThresholdPercent` is `65`, and
`imageMaximumGCAge` is `168h0m0s` in each node's `/configz` response, along with
node, Vault, and Longhorn health. Repeat the tagged run to check idempotence.
For rollback, restore the drop-in backup or remove only `10-image-gc.conf` if
it did not previously exist, then restart the affected K3s service.


## Kubernetes Event Retention

The server retains Kubernetes events for 24 hours through
`/etc/rancher/k3s/config.yaml.d/10-event-retention.yaml`. The drop-in appends
`event-ttl=24h` to the API-server arguments without changing the base
configuration or token. Expired events cannot be recovered.

Apply only this setting to an existing server:

```sh
ansible-playbook k3s/k3s.yaml --limit k3s_master --tags event-retention --check --diff
ansible-playbook k3s/k3s.yaml --limit k3s_master --tags event-retention
```

A changed drop-in restarts the single K3s server, briefly interrupting the API.
The play waits for API readiness and the server node to become Ready. Workers
are not changed. An unchanged rerun does not restart the server.

Verify the latest server startup log includes `--event-ttl=24h` and check:

```sh
kubectl get --raw /readyz
kubectl get nodes
```

To restore one-hour retention, change the drop-in's value to `event-ttl=1h` in
Git and rerun the same tag. Changes to an existing drop-in also create a backup.

## Traefik Dashboard

`k3s.yaml` can expose a Basic Auth-protected Traefik dashboard at
`http://traefik.home.arpa/dashboard/`, but the route is disabled by default.
K3s's bundled Traefik chart already enables the internal dashboard; when
enabled, the playbook creates the route and a credential Secret only when one
does not already exist, so reruns do not replace the password. On Debian or
Ubuntu K3s nodes, the opt-in path installs `apache2-utils` to create the bcrypt
password hash.

Enable it explicitly:

```sh
ansible-playbook k3s/k3s.yaml \
  -e 'traefik_dashboard_enabled=true'
```

To display the generated password during a trusted interactive bootstrap, opt
in explicitly. Do not use this option in CI or retained logs.

```sh
ansible-playbook k3s/k3s.yaml \
  -e 'traefik_dashboard_enabled=true' \
  -e 'traefik_dashboard_display_initial_credentials=true'
```

Set a known initial password instead of generating one:

```sh
ansible-playbook k3s/k3s.yaml \
  -e 'traefik_dashboard_enabled=true' \
  -e 'traefik_dashboard_password=replace-with-a-strong-password'
```

Change the hostname or skip dashboard bootstrap when needed:

```sh
ansible-playbook k3s/k3s.yaml \
  -e 'traefik_dashboard_hostname=traefik.example.internal'

ansible-playbook k3s/k3s.yaml \
  -e 'traefik_dashboard_enabled=false'
```

Setting `traefik_dashboard_enabled=false` does not delete a route that was
previously created; remove that route explicitly if you no longer want to
expose the dashboard.

The route uses the HTTP `web` entry point to match the existing local ingress
pattern. Basic Auth protects access but does not encrypt the password in
transit; move it to HTTPS before using it beyond a trusted local network.

For an additional API certificate name, such as a load balancer DNS name, pass
it when installing the server:

```sh
ansible-playbook k3s/k3s.yaml \
  -e 'k3s_server_extra_args=--tls-san=k3s.example.internal'
```

## `firewall.yaml`

`firewall.yaml` adds the K3s inter-node UFW rules without enabling UFW or
changing its default policy. Run the bootstrap playbook first when the host
needs the baseline UFW policy.

```sh
ansible-playbook k3s/firewall.yaml
```

The default `vxlan` backend allows TCP 6443 to servers, TCP 10250 between
nodes, and UDP 8472 between nodes. For a WireGuard-native Flannel backend:

```sh
ansible-playbook k3s/firewall.yaml \
  -e 'k3s_flannel_backend=wireguard-native'
```

To permit `kubectl` access from the Ansible controller or another trusted
client network, define `k3s_api_allowed_sources` in the ignored local
inventory, then rerun the firewall playbook:

```ini
[k3s:vars]
k3s_api_allowed_sources=["192.0.2.0/24"]
```

Replace the example subnet with the trusted client's LAN subnet. Keep local
network addresses out of the committed example inventory.

## `argocd.yaml`

`argocd.yaml` installs the official multi-tenant Argo CD manifest on the K3s
server. It uses K3s's bundled `kubectl`, pins the Argo CD release, creates a
Traefik Ingress for `argocd.home.arpa`, and waits for the API server and
application controller to be ready. The notifications controller defaults to
`warn` logging so routine trigger evaluations are not emitted; override
`argocd_notifications_log_level` when temporary INFO or DEBUG output is needed.

```sh
ansible-playbook k3s/argocd.yaml
```

The default `standard` profile is the upstream non-HA manifest. For a cluster
with the capacity for the upstream HA deployment, select it explicitly:

```sh
ansible-playbook k3s/argocd.yaml \
  -e 'argocd_install_profile=ha'
```

The playbook pins the default release in `argocd_version`. The **Argo CD Patch
Updates** workflow checks upstream releases daily and on manual dispatch. It
opens one draft PR per new stable patch on the pinned minor line. Closing a PR
skips that release. Review and merge the pin, then run the playbook to deploy.
Change the pin manually for minor or major upgrades.

Override the published hostname for a different local DNS name:

```sh
ansible-playbook k3s/argocd.yaml \
  -e 'argocd_hostname=argocd.example.internal'
```

The Ingress follows the existing homelab HTTP pattern and uses HTTPS for its
connection to Argo CD. Argo CD's upstream self-signed backend certificate is
accepted only by Traefik for that in-cluster connection. For a temporary
local-only session instead, use:

```sh
sudo k3s kubectl -n argocd port-forward service/argocd-server 8080:443
```

The initial username is `admin`. To display the generated initial password at
the end of a trusted interactive playbook run, opt in explicitly. This writes
the password to the Ansible output, so do not use it in CI or retained logs.

```sh
ansible-playbook k3s/argocd.yaml \
  -e 'argocd_display_initial_credentials=true'
```

The initial-password Secret may be removed after the first successful login.
To retrieve it directly before then, use a trusted terminal:

```sh
sudo k3s kubectl -n argocd get secret argocd-initial-admin-secret \
  -o jsonpath='{.data.password}' | base64 --decode; echo
```

## `longhorn.yaml`

`longhorn.yaml` installs the host prerequisites on every Debian-family K3s node.
That includes iSCSI and NFS clients for Longhorn volumes and the CIFS mount
helper used by the external backup target. The playbook also
stops and masks unused `multipathd` units after confirming the hosts have no
active multipath maps; Longhorn volumes must not be claimed by multipath.
The Longhorn Argo CD Application and its Helm values live in the separate
`cluster-state` repository, which is the source of truth for cluster workloads.

Install the host prerequisites before merging the Longhorn `cluster-state` PR:

```sh
ansible-playbook k3s/longhorn.yaml
```

Set `longhorn_backup_host` under `[k3s:vars]` in the ignored local inventory.
The playbook verifies TCP/445 connectivity from every node to that backup host.
It does not mount the share or handle SMB credentials; Vault and the Vault
Secrets Operator provide those credentials to Longhorn from `cluster-state`.

Do not add Longhorn manifests to this repository or apply them directly: Argo CD
reconciles them from `cluster-state`. The chart exposes the Longhorn UI at
`http://longhorn.home.arpa` through Traefik. Its ingress has no TLS or
authentication middleware; access relies on the trusted private network.
Keep it private and review authentication and TLS before expanding access.
The route is owned by
[`applications/longhorn/longhorn.yaml`](https://github.com/jonfairbanks/cluster-state/blob/main/applications/longhorn/longhorn.yaml).
