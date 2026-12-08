# Users

## Editing a user's identity verification {#kyc}

Use the "Identity verification" section on the "Overview" tab of the user details: click "Mark as verified" for an unverified user, "Edit identity" for a verified one. Enter the name and the ID number and save. The status becomes verified and the method is recorded as "Operator". Ops and super admins can do this.

Only the masked ID number is stored, so changing the information later needs the full ID number again.

One ID can be bound to a limited number of accounts; beyond that the change is refused.

"Withdraw verification", once confirmed, sets the status back to unverified and frees the slot of that ID. Both operations notify the user and are written to the operation records.

A deployment without an identity requirement does not have this section.

## Viewing the full name {#reveal}

The name is masked by default. In the "Identity verification" section of the user details click "Show" next to the name to see this user's full name. No reason is asked, and each view writes an operation record.

The ID number is always masked; no role can see it in full. The read-only role has no "Show" button.

## Freezing and unfreezing {#freeze}

A frozen user cannot sign in or create resources; running instances are stopped and the data is kept.

You may add a note, which is written to the operation record.

On unfreezing the user is notified; the user has to start the instances again.

Ops and super admins can do this.

## How account deletion is handled {#delete}

After a user requests deletion there is a 7-day cooling-off period, during which the user can withdraw the request.

When the period ends, an account with no unreleased instances or data disks, a balance of 0 and no organization that has other members is deleted automatically; otherwise the request is rejected automatically and the user is told what is missing.

Normally nothing needs to be done. "Deletion requests" lists every request with the end of its cooling-off period; when really necessary a super admin can "Reject" one, and the reason is sent to the user.

## Adjusting a user's quota {#quota}

Under "Quota" on the "Instances" tab of the user details you can set this user's own limits on GPUs, instances and data disks; a reason is required.

Fields left empty follow the global settings, see [Quotas and limits](settings.md#quota).

## Organizations {#orgs}

An organization is a space several users share; each member uses their own wallet.

Ops can "Remove" members and "Dissolve" an organization. "Make owner" is for super admins only, because the owner can see members' balances and spending.

Dissolving ends every membership and invitation and deletes the organization's private network gateways.
