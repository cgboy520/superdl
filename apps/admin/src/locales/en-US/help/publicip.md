# Public IPs

## Adding an address {#add}

A dedicated instance can have a public IP. The site first brings the public address to the platform's machines; users can bind it once it is added here with "Add address".

- "Address" is the public address.
- If the site maps the public address to an internal one, enter that internal address under "Internal address". Leave it empty when the public address is routed to the machines directly.
- A machine needs at most as many addresses as it has GPUs, one per instance.

A disabled address is not given to new bindings; an instance that already has it keeps it. Only an address nothing is bound to can be deleted.

## Price and limit {#price}

"Settings → Billing & quotas" has two parameters: the monthly price of a public IP and the maximum number per user. A price of 0 means no charge.

The first month is charged at binding and the address renews every month at the price in force then, also while the instance is stopped. When the balance cannot cover a renewal the address is taken back and the user is notified. Releasing gives no refund.

## Taking an address back {#release}

Ops can "Take back" an address that is abused. It is removed from the instance at once and the user is notified. The paid month is not refunded; if a refund is due, make an adjustment on the Finance page.

## Who held an address at a given time {#records}

"Binding records" keeps every binding, released ones included. Filter by address and compare the bound and released times to find the user and the instance that held the address at that moment.
