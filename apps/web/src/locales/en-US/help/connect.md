## SSH {#ssh}

Instances accept key login only. There is no password login.

1. Add an SSH public key in [Account settings]({{console}}/settings) and select it when you create the instance.
2. Once the instance is Running, copy the full command from **Connect** on the instance page. It looks like this:

   ```
   ssh -p <port> root@<host>
   ```

3. If you keep several private keys, name the matching one with `-i`:

   ```
   ssh -i ~/.ssh/id_ed25519 -p <port> root@<host>
   ```

The port is assigned when the instance is created and stays the same across stops and starts.

## Generating an SSH key {#generate-key}

**On the page.** Choose "Generate a key" when creating an instance or in [Account settings]({{console}}/settings): the public key is added to your account and the private key is downloaded to your computer. The platform does not keep the private key; if you lose it, use a new one. Name the downloaded file with `-i` when you log in:

```
chmod 600 ~/Downloads/<private key file>
ssh -i ~/Downloads/<private key file> -p <port> root@<host>
```

Windows does not need the first command. If the button is missing, the browser is too old; use the way below.

**On your computer.** Run:

```
ssh-keygen -t ed25519
cat ~/.ssh/id_ed25519.pub
```

The first command creates a key pair; pressing Enter at every prompt is fine. The second prints the public key. Copy the whole line and add it under SSH keys in [Account settings]({{console}}/settings). The private key (`~/.ssh/id_ed25519`) stays on your computer; never send it to anyone.

## JupyterLab {#jupyter}

Choose **Open JupyterLab** under **Connect** on the instance page. It opens directly, with nothing to type.

- The entry link works once and expires quickly. If you see "unauthorized", go back to the page and open it again.
- If the link may have leaked, reset the token on the same page. Old links stop working at once. A running instance restarts automatically, so save your work first.

## Connecting instances to each other {#between}

Your instances reach each other on any port and protocol. Other accounts cannot reach them.

- Use the **Internal address** shown under **Connect** on the instance page, for example in an MPI hostfile or as the master address of a distributed training job. The address can change when the instance restarts.
- For SSH from one instance to another, select the same key for both when you create them and connect with agent forwarding: `ssh -A -p <port> root@<host>`, then `ssh root@<internal address>`.
- Traffic between instances on different servers shares the instance's network bandwidth.

## Port mapping {#ports}

Open a service inside the instance to the outside, for example TensorBoard or a web service of your own.

- Add the instance's TCP ports under **Connect** on the instance page, up to 5 per instance. After saving, each port shows the outside address to use.
- The service must listen on `0.0.0.0`. A service that listens on `127.0.0.1` only is not reachable from outside.
- An outside address stays the same across stops and starts. Removing a port and adding it again gives it a new one.
- Anyone who knows the address can reach a mapped port, so protect the service with a login of its own.

## Public IP {#public-ip}

A dedicated instance can have a public IP of its own. Others reach the instance at this address, and the instance uses it when it connects to the Internet.

- Bind it under **Connect** on the instance page. A running instance takes the address after a restart; a stopped one takes it when it next starts.
- Once it is active, every TCP and UDP port is open except the few listed in the same place, and you can log in with `ssh root@<public IP>`. Protect your services with a login of their own.
- A stopped instance keeps its address and gets the same one back when it starts.
- It is billed by the month, also while the instance is stopped: the first month is charged when you bind it and it renews every month. The price is shown when you bind.
- If your balance cannot cover a renewal, the address is taken back and a running instance restarts once. You are notified before the month ends.
- Releasing the address gives no refund. A running instance keeps it until it stops or restarts, at the latest until the paid month ends.

## When a key takes effect {#keys}

- The keys an instance accepts are chosen when it is created.
- After you delete a key, new instances and restarted instances no longer accept it. A running instance keeps accepting it until its next restart, so restart it if the key must stop working now.

## If you cannot connect {#cannot-connect}

See [Troubleshooting](trouble.md#ssh).
