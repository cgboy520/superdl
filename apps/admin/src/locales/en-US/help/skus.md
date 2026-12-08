# Specs and pricing

## Creating a spec {#new}

A spec = GPU + type + configuration + price. What users see in the market are the specs listed here.

Click "New spec" and choose the GPU and the type first; a Shared spec also needs a share size. The configuration is the vCPU, memory and system disk that go with each card (or each share).

There is no name to enter: it is built from the GPU, the type and the share, and "Shown in the market as" under "Advanced" displays it.

"Sellable estimate" on the right is computed live from the nodes that are online. "Save only" creates the spec without listing it; "Save and list" is unavailable while the estimate is 0.

Creating and changing specs is for super admins.

## Sizing the shares of a Shared spec {#share}

Cards that support hardware slicing (such as A100 and H100): choose one under "Share size". One model can use only one size across the platform, and while a spec of it is on sale only that size can be chosen; to change it, first delist the Shared specs of that model and wait for their instances to be released.

Other cards: enter "VRAM per share" and "Shares per GPU". VRAM per share × shares cannot exceed the card's VRAM.

More shares allow a lower unit price, but users on the same card affect each other's performance more.

## Compute per share and share count {#oversell}

VRAM per share is a hard limit. Compute per share defaults to an even split of the card, for example 25% each with 4 shares per GPU.

"Compute per share" can be changed under "Advanced"; the total next to it is shares × compute per share. When the total exceeds 100%, users on the same card slow each other down when they are all busy.

Raising the shares or the compute per share affects only instances created afterwards. Before raising, look at the GPU utilisation of the Shared type under [Monitoring]({{console}}/monitoring) and raise only when it stays below 60% over time.

## Pricing and price changes {#price}

"Price" is per card per hour, per share per hour for Shared, and per hour for CPU specs. Plan discounts and the spot discount are set once under [Settings]({{console}}/settings) › Billing & quotas; see [What the billing parameters mean](settings.md#policy).

A price change takes effect on saving, with no confirmation, and affects only instances created afterwards and later renewals.

## Listing and delisting {#onoff}

"List" and "Delist" are in the spec's "More" menu and take effect at once.

After delisting, users cannot create new instances of the spec; existing instances are unaffected and can still be renewed.

Listing is held back when no node of the same type is online; you can confirm with "List anyway". A spec whose model is not recognised cannot be listed.

The GPU and the type cannot be changed after creation; create a new spec instead. The share size of a hardware-sliced card can be changed only after delisting.
