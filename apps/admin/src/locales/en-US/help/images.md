# Images

## Adding an image {#add}

Push the image to the registry entered under [image registry](settings.md#registry) first, then click "New image" under "Platform images" to register its address.

The image address must end with `@sha256:` and the digest. A tag can be pushed over, while nodes keep using the old content they have cached, so an address with only a tag is not accepted.

## What prewarming is {#prewarm}

Prewarming downloads an image to the nodes ahead of time. Once the "Prewarm" switch of an image is on, the platform downloads it to every online node with a GPU.

"Nodes cached" is the number of nodes that already hold the image. An instance placed on a cached node does not download the image again and starts clearly faster; on a node without it, the first start downloads it first.

New nodes are filled in automatically; nothing needs to be done by hand. Click "Prewarm now" to fill the gaps at once.

After pushing an image again, change the image address to the new `@sha256:` digest; every node then caches it again.

## Prewarming did not finish {#failed}

Expand an image to see its cache status on each node; failed nodes carry the failure.

Common reasons: wrong registry credentials, not enough disk on the node, the node is offline. Click "Prewarm now" once it is fixed.

## Images uploaded by users {#user}

Users can upload their own images; the limits on single size, count and total space are under [Quotas and limits](settings.md#quota).

Under "User images" you can see each user's usage and delete images that should not be kept. After deletion, instances using the image fail to start next time, and the user can no longer create instances from it.

You may add a note when deleting; it is written to the operation record.
