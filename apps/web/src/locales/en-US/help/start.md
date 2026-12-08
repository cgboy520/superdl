## Four steps to a running instance {#steps}

1. **Sign up and log in.** Enter the phone number or email the sign-up page asks for and confirm the code. No password is needed to start.
2. **Top up.** Add funds under [Billing]({{console}}/billing). Sites that require identity verification ask for it first; see [Account and security](account.md#real-name).
3. **Rent.** Pick a spec in the [Marketplace]({{console}}/market), choose **Rent**, then select an image and an SSH key and create the instance.
4. **Connect.** Once the instance is Running, copy the SSH command from **Connect** on the instance page, or open JupyterLab. See [Connecting](connect.md).

## Before you create one {#before}

**An SSH public key.** Instances accept key login only. If you do not have a key yet, generate one on your own computer:

```
ssh-keygen -t ed25519
cat ~/.ssh/id_ed25519.pub
```

Add the output of the second command under SSH keys in [Account settings]({{console}}/settings).

**Balance.** Pay-as-you-go and spot instances need enough balance to cover a short stretch of running time; a subscription is paid in full up front. The create page tells you when the balance is short.

## When you are done {#after}

- **Stop** it if you will come back: GPU billing stops and the instance disk is kept.
- **Release** it if you will not: the instance and its instance disk are deleted for good. Data disks are not touched and must be deleted separately.

See [Billing](billing.md) for the charges and [Storage and data](data.md) for what happens to your files.
