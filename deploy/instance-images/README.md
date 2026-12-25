# Instance images (build source of the platform image catalogue)

`image_ref` in the `images` table points at images built here. The platform **does not override command/args** when creating Pods (see `app/core/k8s/orchestrator.py::build_instance_pod`), so every platform image must satisfy the contract below on its own.

## Service containers are outside this contract

The contract below governs platform images of the **dev-box form** (`workload_type='dev'`, SSH + JupyterLab).
Service instances (`workload_type='service'`, see [../../docs/reference/services.md](../../docs/reference/services.md)) run the user's own image; the platform only requires listening for HTTP on the declared `service_port`, bound to `0.0.0.0`.

Service containers **do not need**: a built-in sshd, a built-in JupyterLab, the `JUPYTER_TOKEN` / `AUTHORIZED_KEYS` environment variables, the `superdl_jupyter_auth` extension, the Jupyter package set, or their own API key auth (the gateway `SecurityPolicy.extAuth` handles it).
Two optional items: with a declared `health_path`, answer 2xx on that path (it is both the startupProbe and the readinessProbe); with "also enable SSH" ticked, sshd is required and the SSH items below apply again.

The only platform-injected headers a container may trust are `x-superdl-endpoint` and `x-superdl-key-id` (the gateway `headersToBackend` allow-list); **any other header of the same name may be forged by the client**.

## Platform image contract (an instance that violates it is unusable)

| Convention | Requirement |
|---|---|
| Jupyter listening | `--ip=0.0.0.0`, port `8888` |
| Jupyter auth | Read the environment variable `JUPYTER_TOKEN` as the token, **startup must fail when it is missing**; **`--IdentityProvider.token="$JUPYTER_TOKEN"` must be passed explicitly** (the command line outranks configuration files). Load the `superdl_jupyter_auth` extension: `/superdl-bootstrap` one-time ticket (single use, 60 s, HMAC key = the token itself) sets a first-party cookie once redeemed, the token never enters the URL |
| Jupyter default UI | `--ServerApp.default_url=/lab`, 302 to `/lab` after the ticket is redeemed; the UI language defaults to zh-CN (`lab-overrides.json`, users can change it in settings) |
| Jupyter terminal | The entrypoint exports `SHELL=/bin/bash`, appends `-l` outside a tty for a login shell reading `/etc/profile.d/superdl-env.sh`; the base must ship bash |
| Jupyter process | Started by a supervisor loop (not exec as PID 1), giving up only after 5 consecutive immediate exits |
| Jupyter Origin | Read the environment variable `JUPYTER_ALLOW_ORIGIN` (this instance's domain) as `ServerApp.allow_origin`; **never hard-code `'*'`** |
| Jupyter packages | Every image installs `jupyterlab` / `jupyter-ai[jupyternaut,magics]` / `jupyter-resource-usage` / `jupyterlab-language-pack-zh-CN` / `ipykernel` |
| jupyter-ai | Must carry the `[jupyternaut,magics]` extra. The entrypoint also delivers the model provider allow-list (`openai` / `anthropic` / `github_copilot` / `ollama` / `ollama_chat`) and the explicit default persona (`::jupyter_ai_jupyternaut::`) |
| Supplementary group naming | The entrypoint adds a `hostgrp<gid>` record for each host video/render supplementary group injected at runtime and writes `root` into its member list (sshd rebuilds supplementary groups from `/etc/group`) |
| CUDA compat | Probe `cuInit` at startup: only on failure remove `*/compat` from `LD_LIBRARY_PATH`; restore it if it still fails |
| SSH session environment | The entrypoint writes PID 1's environment to `/etc/environment` (PAM) and `/etc/profile.d/superdl-env.sh` (login shell). **Deny-list, not allow-list**: drop `JUPYTER_TOKEN` / `AUTHORIZED_KEYS`, variables containing TOKEN/SECRET/PASSWORD/KEY/CREDENTIAL, and shell-private variables; **sensitive values never touch disk** |
| SSH session limits | The entrypoint writes the container's own open-files limit to `/etc/security/limits.d/superdl.conf` for `root` and every other user; without it `pam_limits` leaves an SSH session at 1024 |
| SSH availability | sshd needs the capabilities `SYS_CHROOT` / `SETUID` / `SETGID`, part of the set `tenant_security_context()` adds back after drop ALL (the container runtime's default set plus `SYS_NICE` / `SYS_PTRACE`). The entrypoint runs `chmod g-w,o-w /root` before starting sshd (StrictModes), whatever mode the instance disk arrives with |
| User-installed packages | Must land on the instance disk: the entrypoint sets `PYTHONUSERBASE=/root/.local` + `PIP_USER=1`, prepends `/root/.julia` to `JULIA_DEPOT_PATH` (copying the image's `environments/vX.Y` there). `/opt/conda`, `/opt/julia` live in the container's writable layer and vanish when the Pod is recreated. `profile.d` defines a `pip` wrapper that turns `--user` off while `$VIRTUAL_ENV` is set |
| Lab settings directory | `lab-overrides.json` is placed at build time in the root-owned `/opt/superdl/labsettings`; the entrypoint points `--LabApp.app_settings_dir` at it instead of the base's default `<app_dir>/settings` |
| SSH host key | Generated once and persisted on the instance disk (`/root/.ssh/host_keys`), with symlinks under `/etc/ssh` |
| SSH public keys | Read the environment variable `AUTHORIZED_KEYS` (multi-line) and **unconditionally overwrite** `~/.ssh/authorized_keys` (an empty value empties the file too); sshd listens on `22`, key login only |
| Working directory | User data lives in `/root` (the instance disk mount point); data disks mount at `/data` or the path the user chose (`/data*`, `/workspace*`, `/mnt/<name>`), tenant storage under `/mnt/org/<name>`. Jupyter's root is `/` with `/root` as the starting directory so all of them are browsable |
| HOME and runtime directories | `HOME=/root`, Jupyter's data directory under `/root`. **The runtime and config directories live in the container's writable layer**: `JUPYTER_RUNTIME_DIR=/run/jupyter`, `JUPYTER_CONFIG_DIR=/run/jupyter-config`, neither on the instance disk |
| RDMA userspace | `libibverbs1`, `ibverbs-providers` (mlx5 provider) and `librdmacm1` are installed: NCCL uses RoCE only when it can load libibverbs and a provider, otherwise it falls back to TCP sockets |
| Base image | A CUDA runtime compatible with the SKU's `cuda_max`; the Dockerfile ends with `ENV NVIDIA_VISIBLE_DEVICES=void` overriding the nvidia/cuda base's `all`, so visible cards come only from the container env injected by HAMi / the device plugin |
| Container logs | The entrypoint pipes its own and Jupyter's stdout/stderr through `sed` to strip `token=` values before they reach the container log; Alloy strips once more on the log pipeline side |

## Default image matrix (the bundled catalogue)

Selection rules (2026-12 baseline):

- **Two CUDA main lines**: `cu130` = latest stable (Turing and newer, Blackwell included) and `cu126` = the last stable line that still supports **Volta (V100, sm_70)**. PyTorch 2.14.1 is both: the newest release with a matching torchvision (2.15.0 is cu132-only and has no torchvision yet), and the last cu126 build; cu128 / cu129 builds dropped Volta, CUDA 13 dropped it altogether.
- **Community versions**: the PyTorch / TensorFlow releases most projects pin, each on an official CUDA build that still carries sm_70: PyTorch 2.8.0 (cu126), 2.5.1 (cu124), 2.1.2 (cu121), TensorFlow 2.15.1 (last Keras 2 default). Their Python is the one the community pairs with them, not the highest.
- **CUDA value** follows the CUDA the framework's official wheels are published for; the `nvidia/cuda` base minor version is aligned with it. TensorFlow ships its own CUDA 12 libraries (`[and-cuda]`), so it sits on a CUDA 12 Miniconda line.
- **Framework images use the Miniconda image of the same line (CUDA + Python) as their parent.** No rc/beta.
- **Python 3.10 images** (PaddlePaddle vendor bases, the cu121 line) take `jupyter-ai[jupyternaut,magics]==3.1.3` + `ipykernel==7.3.0`: jupyter-ai 3.2 needs jupyter-ai-jupyternaut 0.1.0rc0+ (Python >= 3.11).

| Image tag | Framework | Python | CUDA | Base |
|---|---|---|---|---|
| `miniconda:26.9.4-cu130-py313` | — (clean conda) | 3.13 | 13.0 | `nvidia/cuda:13.0.3-cudnn-devel-ubuntu24.04` |
| `pytorch:2.14.1-cu130-py313` | PyTorch 2.14.1 + torchvision 0.29.1 | 3.13 | 13.0 | ↑ same-line miniconda |
| `paddle:3.3.1-cu130-py310` | PaddlePaddle 3.3.1 | 3.10 | 13.0 | `paddlepaddle/paddle:3.3.1-gpu-cuda13.0-cudnn9.13` |
| `miniconda:26.9.4-cu126-py313` | — (clean conda) | 3.13 | 12.6 | `nvidia/cuda:12.6.3-cudnn-devel-ubuntu24.04` |
| `pytorch:2.14.1-cu126-py313` | PyTorch 2.14.1 + torchvision 0.29.1 (V100 line) | 3.13 | 12.6 | ↑ same-line miniconda |
| `tensorflow:2.22.0-cu126-py313` | TensorFlow 2.22.0 `[and-cuda]` | 3.13 | 12 (own libs) | ↑ same-line miniconda |
| `paddle:3.3.1-cu126-py310` | PaddlePaddle 3.3.1 | 3.10 | 12.6 | `paddlepaddle/paddle:3.3.1-gpu-cuda12.6-cudnn9.5` |
| `miniconda:26.9.4-cu126-py312` | — (clean conda) | 3.12 | 12.6 | `nvidia/cuda:12.6.3-cudnn-devel-ubuntu24.04` |
| `pytorch:2.8.0-cu126-py312` | PyTorch 2.8.0 + torchvision 0.23.0 + torchaudio 2.8.0 | 3.12 | 12.6 | ↑ same-line miniconda |
| `miniconda:26.9.4-cu124-py311` | — (clean conda) | 3.11 | 12.4 | `nvidia/cuda:12.4.1-cudnn-devel-ubuntu22.04` |
| `pytorch:2.5.1-cu124-py311` | PyTorch 2.5.1 + torchvision 0.20.1 + torchaudio 2.5.1 | 3.11 | 12.4 | ↑ same-line miniconda |
| `miniconda:26.9.4-cu121-py310` | — (clean conda) | 3.10 | 12.1 | `nvidia/cuda:12.1.1-cudnn8-devel-ubuntu22.04` |
| `pytorch:2.1.2-cu121-py310` | PyTorch 2.1.2 + torchvision 0.16.2 + torchaudio 2.1.2 (numpy < 2) | 3.10 | 12.1 | ↑ same-line miniconda |
| `tensorflow:2.15.1-cu121-py310` | TensorFlow 2.15.1 `[and-cuda]` | 3.10 | 12.2 (own libs) | ↑ same-line miniconda |
| `datascience:2026.12-py314` | Data science stack (no framework, no CUDA): R + Julia + pandas/scikit-learn/scipy/matplotlib/seaborn/statsmodels | 3.14 | none | `quay.io/jupyter/datascience-notebook` (digest snapshot of `latest`, 2026-12-07) |

Known gaps:

- **No PyTorch 2.15**: published for cu132 only and without a matching torchvision; take it when torchvision follows.
- **PyTorch 2.14.1 images have no torchaudio** (torchaudio stopped at 2.11.0); the community images have all three.
- **Blackwell (sm_100 / sm_120) runs only on the cu130 line**; the cu126 / cu124 / cu121 images stop at Hopper.
- **PaddlePaddle CUDA lines follow the vendor**; the platform contract layer is added on top of the official base, not self-built.

## Build and push

One `Dockerfile` + `entrypoint.sh` + `superdl_jupyter_auth.py` + `lab-overrides.json`, the build context is this directory. `BASE_IMAGE` is required and bases are always pinned by digest.

- CUDA base → Miniconda image: also pass `MINICONDA_INSTALLER`, the matching official SHA-256 as `MINICONDA_SHA256`, `CONDA_PATH_PREFIX` and `JUPYTER_PACKAGES`; change the hash together with the installer.
- Miniconda image → framework image: use the Miniconda artifact of the same line as `BASE_IMAGE`, pass `FRAMEWORK_PIP` and optionally `FRAMEWORK_PIP_INDEX`.
- Vendor framework base → platform image: pass `JUPYTER_PACKAGES`, use the base's own Python/pip, do not pass Miniconda installer arguments or `CONDA_PATH_PREFIX`.
- `MIRROR` (optional, e.g. `http://mirrors.example.com`): the image's Ubuntu and NVIDIA CUDA apt sources, `/etc/pip.conf` and the system `.condarc` point at the site mirror (layout `<MIRROR>/ubuntu/`, `<MIRROR>/cuda/<distro>/x86_64/`, `<MIRROR>/pypi/simple/`, `<MIRROR>/conda/pkgs/main`, `<MIRROR>/conda/conda-forge`), for the build and for the users of the image. Empty = the base's upstream sources. A mirror that is reachable only inside the site makes the image install packages only there.

One `apt full-upgrade` runs after every install step; the OpenSSH version follows the base OS (24.04 → 9.6p1, 22.04 → 8.9p1) and is not built from source; that layer is about **4GB** on a CUDA base and does not hold CUDA packages.

```bash
cd deploy/instance-images
REG=<registry>/superdl
MIRROR=<site mirror, or empty>
B=(--push --provenance=false --build-arg MIRROR=$MIRROR)
JUP="jupyterlab==4.6.7 jupyter-ai[jupyternaut,magics]==3.2.0 jupyter-resource-usage==1.3.1 jupyterlab-language-pack-zh-CN==4.5.post3 ipykernel==7.4.0"
JUP310="jupyterlab==4.6.7 jupyter-ai[jupyternaut,magics]==3.1.3 jupyter-resource-usage==1.3.1 jupyterlab-language-pack-zh-CN==4.5.post3 ipykernel==7.3.0"
# Miniconda 26.9.4-1 installers (SHA-256 from repo.anaconda.com/miniconda/)
declare -A SHA=([py313]=f210d607d85cb52592396eebbdf62c38c9bca868a3a18681368955c76412888b
  [py312]=166b7a31c8526e558857a905735734836e5b7163fae86d0c377e0997171bd467
  [py311]=6dcf907532813e1007605cbcbd3012becb348de2657f9faaf03494b864faa240
  [py310]=81bfa35fce144539936005e4774c83d29121813501edca543535898c6913b11c)
mc() { # mc <line> <py> <nvidia/cuda base@digest> <jupyter set>
  docker buildx build "${B[@]}" -t $REG/miniconda:26.9.4-$1-$2 --build-arg BASE_IMAGE=$3 \
    --build-arg MINICONDA_INSTALLER=Miniconda3-${2}_26.9.4-1-Linux-x86_64.sh --build-arg MINICONDA_SHA256=${SHA[$2]} \
    --build-arg CONDA_PATH_PREFIX=/opt/conda/bin: --build-arg JUPYTER_PACKAGES="$4" .
}
fw() { # fw <tag> <miniconda tag@digest> <pip args> [index]
  docker buildx build "${B[@]}" -t $REG/$1 --build-arg BASE_IMAGE=$REG/$2 --build-arg FRAMEWORK_PIP="$3" \
    ${4:+--build-arg FRAMEWORK_PIP_INDEX=$4} .
}
PT=https://download.pytorch.org/whl
mc cu130 py313 nvidia/cuda:13.0.3-cudnn-devel-ubuntu24.04@sha256:<digest> "$JUP"
fw pytorch:2.14.1-cu130-py313 miniconda:26.9.4-cu130-py313@sha256:<digest> "torch==2.14.1+cu130 torchvision==0.29.1+cu130" $PT/cu130
mc cu126 py313 nvidia/cuda:12.6.3-cudnn-devel-ubuntu24.04@sha256:<digest> "$JUP"
fw pytorch:2.14.1-cu126-py313 miniconda:26.9.4-cu126-py313@sha256:<digest> "torch==2.14.1+cu126 torchvision==0.29.1+cu126" $PT/cu126
fw tensorflow:2.22.0-cu126-py313 miniconda:26.9.4-cu126-py313@sha256:<digest> "tensorflow[and-cuda]==2.22.0"
mc cu126 py312 nvidia/cuda:12.6.3-cudnn-devel-ubuntu24.04@sha256:<digest> "$JUP"
fw pytorch:2.8.0-cu126-py312 miniconda:26.9.4-cu126-py312@sha256:<digest> "torch==2.8.0+cu126 torchvision==0.23.0+cu126 torchaudio==2.8.0+cu126" $PT/cu126
mc cu124 py311 nvidia/cuda:12.4.1-cudnn-devel-ubuntu22.04@sha256:<digest> "$JUP"
fw pytorch:2.5.1-cu124-py311 miniconda:26.9.4-cu124-py311@sha256:<digest> "torch==2.5.1+cu124 torchvision==0.20.1+cu124 torchaudio==2.5.1+cu124" $PT/cu124
mc cu121 py310 nvidia/cuda:12.1.1-cudnn8-devel-ubuntu22.04@sha256:<digest> "$JUP310"
fw pytorch:2.1.2-cu121-py310 miniconda:26.9.4-cu121-py310@sha256:<digest> "torch==2.1.2+cu121 torchvision==0.16.2+cu121 torchaudio==2.1.2+cu121 numpy<2" $PT/cu121
fw tensorflow:2.15.1-cu121-py310 miniconda:26.9.4-cu121-py310@sha256:<digest> "tensorflow[and-cuda]==2.15.1"

PADDLE=ccr-2vdh3abv-pub.cnc.bj.baidubce.com/paddlepaddle/paddle
for pair in "cu130:3.3.1-gpu-cuda13.0-cudnn9.13" "cu126:3.3.1-gpu-cuda12.6-cudnn9.5"; do
  docker buildx build "${B[@]}" -t "$REG/paddle:3.3.1-${pair%%:*}-py310" \
    --build-arg BASE_IMAGE="$PADDLE:${pair#*:}@sha256:<digest>" --build-arg JUPYTER_PACKAGES="$JUP310" .
done
docker buildx build "${B[@]}" -t $REG/datascience:2026.12-py314 \
  --build-arg BASE_IMAGE=quay.io/jupyter/datascience-notebook@sha256:<digest of this build> \
  --build-arg JUPYTER_PACKAGES="$JUP" .
```

Pre-push self-check (five steps; re-run after every rebuild that follows any file change under `deploy/instance-images`). Push only when the first four pass:

1. The extension imports on the target base's jupyter_server and prints `ok`.
2. The Jupyter package set is complete, the jupyternaut persona and jupyter-ai-litellm are present, prints `ai ok`; the RDMA userspace libraries resolve, prints `rdma ok`.
3. Start the container with the production capabilities and a `2777` instance disk: an invalid ticket answers 403, a valid ticket redirects to `/lab`, the language setting's default is `zh_CN`.
4. Real SSH public key authentication succeeds and prints `SSHOK`, Python and the supplementary groups are fine; the count of sensitive test values in the session environment is 0 (`grep -c` exits 1 when nothing matches).
5. Push with a robot that has push permission, then read this build's digest; register the digest in the admin console, never the mutable tag.

```bash
IMG=$REG/pytorch:2.14.1-cu130-py313
docker run --rm --entrypoint python $IMG -c "import sys; sys.path.insert(0,'/opt/superdl'); import superdl_jupyter_auth; print('ok')"
docker run --rm --entrypoint bash $IMG -lc 'pip list | grep -iE "jupyterlab |jupyter_ai|jupyter-resource-usage|language-pack|ipykernel";
  python -c "from importlib.metadata import entry_points,version; assert \"jupyternaut\" in [e.name for e in entry_points(group=\"jupyter_ai.personas\")]; version(\"jupyter-ai-litellm\"); print(\"ai ok\")"'
docker run --rm --entrypoint bash $IMG -c 'for l in libibverbs.so.1 libmlx5.so.1 librdmacm.so.1; do ldconfig -p | grep -q "$l" || exit 1; done; echo rdma ok'
FAKE=$(mktemp -d); chmod 2777 $FAKE; ssh-keygen -q -t ed25519 -f /tmp/tkey -N ""
docker run -d --name jcheck --cap-add=SYS_NICE --cap-add=SYS_PTRACE \
  -e JUPYTER_TOKEN=selfcheck -e AUTHORIZED_KEYS="$(cat /tmp/tkey.pub)" \
  -v $FAKE:/root -p 127.0.0.1:18888:8888 $IMG && sleep 28
curl -s -o /dev/null -w '%{http_code}\n' 'http://127.0.0.1:18888/superdl-bootstrap?code=x&exp=1&sig=y'
TIK=$(python3 -c 'import hmac,hashlib,time;e=str(int(time.time())+60);print(f"code=c0&exp={e}&sig="+hmac.new(b"selfcheck",f"c0.{e}".encode(),hashlib.sha256).hexdigest())')
curl -s -o /dev/null -D - -c /tmp/jar "http://127.0.0.1:18888/superdl-bootstrap?$TIK" | grep -i '^location:'
curl -s -b /tmp/jar 'http://127.0.0.1:18888/lab/api/settings/@jupyterlab/translation-extension:plugin' \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["schema"]["properties"]["locale"]["default"])'
IP=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' jcheck)
ssh -i /tmp/tkey -o StrictHostKeyChecking=no -o BatchMode=yes root@$IP 'echo SSHOK; python -V; id -Gn'
docker exec jcheck sh -c 'cat /etc/environment /etc/profile.d/superdl-env.sh | grep -ciE "selfcheck|ssh-ed25519"'
docker rm -f jcheck; rm -rf $FAKE
docker login <registry> -u 'robot$superdl+push'
docker push $IMG
echo "$IMG@$(docker inspect --format '{{index .RepoDigests 0}}' $IMG | cut -d@ -f2)"
```

GPU availability is verified on a node with cards: after pushing and registering in the admin console, create an instance and run `python -c "import torch;print(torch.cuda.is_available())"` / `tf.config.list_physical_devices('GPU')` / `paddle.utils.run_check()`.

The go-live actions after the push (registering the digest in the admin console, pinning `image_ref` to the digest, changing the ref after re-pushing a tag, the instance ref being a creation-time snapshot) are in `deploy/cluster/runbooks/image-prewarm.md`.
