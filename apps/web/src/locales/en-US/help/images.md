## Platform images {#platform}

Common frameworks, SSH and JupyterLab come preinstalled. Just pick one when you create an instance.

- An image already cached on the server starts quickly. Otherwise it is downloaded first, which can take a few minutes depending on its size.
- Platform images are cached ahead of time on GPU servers only, so a CPU spec downloads the image at its first start.
- An instance cannot change its image later. Create a new instance to use a different one.

## Upload your own {#upload}

Upload a Docker image archive on the [Images]({{console}}/images) page. Once it is imported you can create instances or services from it.

1. Build the image for the CPU architecture of the spec you will rent; amd64 and arm64 are supported. The create page warns you when they do not match.
2. Export it to an archive:

   ```
   docker save my-env:v1 | gzip > my-env.tar.gz
   ```

3. Upload it on the Images page. Accepted: `.tar`, `.tar.gz`, `.tgz`, or a `.zip` containing one of them. One image per archive.

- One archive can be up to {{imageMaxUploadGb}} GB. You can keep up to {{imageMaxCount}} images, {{imageMaxTotalGb}} GB in total. Failed uploads count until you delete them.
- An interrupted upload can be resumed within 24 hours: select the same file again and only the missing parts are sent. Keep the page open until the upload finishes.
- Sites that require identity verification ask for it before uploading.
- In a tenant you can share an image with the other members. Only you can change or delete it.
- An image still used by an instance cannot be deleted.

## If you want SSH and JupyterLab {#dev-image}

Build on a platform image: put its address in the `FROM` line of your Dockerfile, then add your own software. An image built this way starts with SSH and JupyterLab. Open a ticket to get the address of a platform image.

Leave `ENTRYPOINT` alone in your Dockerfile: the platform image's own entry point is what starts SSH and JupyterLab.

Any other image still runs, but only with its own start command, so SSH and JupyterLab will not answer. Such images are a good fit for [Services](services.md).

## Using an image address {#image-url}

You can also type an image address when creating an instance.

- To connect with SSH and JupyterLab, the image needs an SSH server on port 22 and JupyterLab listening on `0.0.0.0:8888` with the value of the `JUPYTER_TOKEN` environment variable as its token.
- Pin the version (a fixed tag, or the `@sha256:…` form) so you never get a stale copy.
- If a private registry needs pull credentials, open a ticket.
