## What a tenant is {#what}

A tenant groups several accounts: private network connections and shared storage are set up once, and the owner and admins can see members' balances and spend. Each member's wallet, bills, invoices and resources stay with their own account. An account can belong to one tenant.

You choose a tenant code when creating it: 2–20 lowercase letters, digits or hyphens, starting with a letter. Members enter it to sign in, and it prefixes the usernames of accounts the tenant creates. The tenant name has 2–40 characters.

Sites that require identity verification ask for it before you create a tenant.

## Roles {#roles}

- **Owner**: the person who created the tenant. Manages all members and roles, can transfer ownership and dissolve the tenant.
- **Admin**: invites and removes members, creates member accounts, sees the finance view, sets up tenant gateways and storage.
- **Member**: uses the private network connections and shared storage the tenant provides.

## Joining a tenant {#join}

**Invite an existing account.** The owner or an admin enters the phone number or email the person signed up with. The person logs in and accepts on the [Tenant]({{console}}/org) page. An invitation is valid for 7 days, and it shows as pending whether or not such an account exists.

**Create member accounts directly.** The owner or an admin can create accounts in bulk. The username is `<tenant code>.<name>`.

- The initial password is shown once, at creation. Save it then.
- The member chooses **Tenant member sign-in** on the login page and enters the tenant code, username and password. At first sign-in they set their own password. Admins can copy a sign-in link from the member list and send it to the member; the link already carries the tenant code.
- These accounts need no identity verification, cannot leave the tenant or delete themselves, and are managed by the tenant.

## What admins can see {#visibility}

The same list is shown before you accept an invitation.

**Visible**: a member's masked email (the masked phone number for an account without an email), the remark admins wrote, role, join date and account status; available balance, spend this month since joining, hourly burn and estimated hours left; the names and states of the member's unreleased dev instances.

**Not visible**: identity verification data, SSH keys, sign-in history, transactions, orders, invoices and refunds, nor an instance's connection details or logs.

Admins cannot top up, start, stop or release anything for a member. Attaching a member's instance to a tenant gateway is the one exception; the member is notified and can always detach it.

In the finance view, spend this month counts from the day the member joined; hourly burn covers running pay-as-you-go and spot instances only; estimated hours left excludes the current hour, which is not settled yet.

## Allocating balance {#balance}

The owner and admins can move part of their own balance to a member, credited at once, and take balance back from accounts the tenant created. Allocated balance can only be spent on the platform. It cannot be refunded or invoiced.

## Managing member accounts {#accounts}

For accounts the tenant created you can:

- **Reset the password**: the account is signed out everywhere and must set a new password at the next sign-in. Do this when a member forgets their password.
- **Turn off sign-in**: the account is signed out everywhere at once and cannot sign in until you allow it again. Its instances keep running.
- **Delete the account**: release all its instances, delete its data disks and take back its balance first.

Removing a member who joined by invitation leaves their account, balance and resources alone; their instances are only detached from the tenant gateways, immediately.

## Tenant storage {#storage}

The owner and admins can mount a storage directory of the tenant's own for all members at `/mnt/org/<name>`, optionally read-only. Enter the directory path, the access user and its key; the key is never shown again after saving. After you save, the platform checks that the directory can be reached; only then is it mounted, and members' instances pick it up from their next start. Removing a mount leaves the stored data untouched.

## Leaving and dissolving {#leave}

- A member who joined by invitation can leave at any time. Admins no longer see your information and your instances are detached from the tenant gateways.
- The owner cannot simply leave: transfer ownership to another member first, or dissolve the tenant.
- Dissolving ends every membership and pending invitation and deletes the tenant gateways. Members' accounts, balances and resources are not affected.
- A tenant that still has accounts it created cannot be dissolved. Delete those accounts first.
