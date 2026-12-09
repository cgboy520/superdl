## Creation failed, or stays in Creating {#create-failed}

An instance that is not ready within a few minutes is marked failed and its resources are freed. Nothing is charged, and a prepaid subscription is returned to your balance in full.

- The usual cause is that the spec has no free capacity right now. Try another spec, or try again later.
- **Events** on the instance page shows the reason.
- With an uploaded image or an image address, check that the image's CPU architecture matches the servers of the spec and that the address can be pulled.

## SSH will not connect {#ssh}

1. Check that the instance is Running.
2. Use the private key that matches the public key selected at creation; with several keys, name it with `ssh -i <path to key>`.
3. Copy the command again from **Connect** on the instance page and check the host and port.
4. If the image is not a platform image, make sure it runs an SSH server; see [Images](images.md#dev-image).

## JupyterLab will not open {#jupyter}

- The entry link works once. Go back to **Connect** on the instance page and choose **Open JupyterLab** again.
- If the image is not a platform image, make sure its JupyterLab listens on `0.0.0.0:8888` and uses the `JUPYTER_TOKEN` environment variable as its token.

## The instance cannot reach an address {#outbound}

Instances reach the internet on any TCP or UDP port, and `ping` works. A few destinations are closed:

- Outbound email on port 25. Send mail through your provider's port 465 or 587.
- Ports 23, 135, 139, 445 and 3389.
- Private addresses. To reach your own network, see [Private network](network.md).

## My instance was stopped {#stopped}

There are three usual causes. **Events** on the instance page and your in-app notices say which:

- **The balance ran out**: top up and start it again; see [Billing](billing.md#arrears).
- **A subscription expired**: renew and start it again.
- **A spot instance was reclaimed**: start it again when capacity is free, or switch it to pay-as-you-go so it is no longer reclaimed.

## No capacity when starting {#no-capacity}

Stopping gives the GPU back. If the spec is fully rented when you start again, wait or pick another spec. A subscription instance that has not expired is not affected: its capacity stays reserved.

## A new data disk does not show up {#disk-missing}

A running instance mounts a newly created data disk at its next start. Restart the instance.

## A service returns 503 {#service-503}

- The service is stopped, or an update is in progress and the new version is not ready yet.
- The service shows Not ready: the container runs but the health check has not passed. Check the logs first, then the health check path and the service port.
- A 401 means the API key is wrong or revoked; see [Services](services.md#auth).

## Still stuck {#ticket}

When you open a ticket, include the instance name, the time it happened and the error text. That speeds things up.
