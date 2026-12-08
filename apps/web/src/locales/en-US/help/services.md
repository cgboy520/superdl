## What it is {#what}

A service publishes a container at an HTTPS address for people or programs to call. The container only has to serve HTTP on the port you declare; it needs neither SSH nor JupyterLab.

## What you fill in {#deploy}

- **Image.** A platform image, one you uploaded, or an image address. Pin the version (a fixed tag, or the `@sha256:…` form): a container that exits is restarted in place, and a moving tag could bring up a different version.
- **Service port.** The port your process actually listens on inside the container. 22 and 8888 cannot be used.
- **Start command and arguments.** The command is split on spaces and executed directly, without a shell. Put arguments that contain spaces in the arguments list, one per line.
- **Environment variables.** A value marked secret is never shown again after saving. When you update the revision, an untouched secret keeps its value. Names starting with `JUPYTER_`, `SUPERDL_` or `NVIDIA_`, and `AUTHORIZED_KEYS`, cannot be used.
- **Health check path.** The service is ready, and receives requests, once this path returns 2xx. Leave it empty and the service is ready as soon as the container starts.
- **SSH access.** Optional, handy for debugging. Select at least one public key. It is decided when you deploy or update the revision and cannot be changed on its own afterwards.

## Access control {#auth}

An API key is required by default. Send it in a request header:

```
Authorization: Bearer <API key>
```

The platform checks the key at the entry point, so your container does not have to.

- The full key is shown once, when it is created. A lost key can only be revoked and replaced.
- A service can have up to 20 active keys.
- You can make a service public in its settings. The change applies within seconds of saving, with no redeploy. If you require keys again later, the existing keys still work.
- While a service is public, anyone who has the address can call it, and you are billed as usual.

## Updating the revision {#update}

An update stops the old revision, then starts the new one. Until the new revision is ready the address returns 503. The address and API keys stay the same, and billing follows the new revision's spec.

- If the new revision fails to start, the old one is kept (stopped). Choose **Start** to go back to it.
- A subscription service cannot be updated. Create a new service to change its spec.

## States and billing {#billing}

A service is billed for the spec it runs on, by the same rules as an instance; see [Billing](billing.md).

- **Not ready**: the container runs but the health check has not passed. Billing continues and the platform does not stop it for you. Check the logs first, then the health check path and the service port.
- **Stopped**: the address returns 503 and no GPU charge accrues. The address and keys are kept and come back when you start it.
- **Out of balance**: handled like an instance. Once the freeze deadline passes, the instance disk is erased; see [Billing](billing.md#arrears).
- **Deleted**: the address stops working at once, every key is revoked and the instance disk is erased. Data disks are not affected.
- A spot instance may be reclaimed, taking the service down with it, so spot is not recommended for public services.
