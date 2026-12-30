# Admins and security

## Creating an admin {#new}

A super admin clicks "New admin" under [Settings]({{console}}/settings) › Security › Admins, enters a username and an initial password and chooses the role. For what each role covers see [Admin roles](help.md#roles).

Everyone uses their own account; the operation records are traced by account.

The review and the payout registration of a refund must be done by two different accounts, so at least two accounts with finance rights are needed; finance and super admin both count.

## Two-factor sign-in {#mfa}

"Admin two-factor sign-in" is switched under [Settings]({{console}}/settings) › Security › Sign-in security. When it is on, every admin binds an authenticator app at the first sign-in and enters a one-time code at every sign-in afterwards.

Binding gives a set of recovery codes for signing in when the authenticator is lost. The account owner can click "Regenerate recovery codes" on the Admins page; the old ones become void at once and the new ones are shown once.

When the recovery codes are used up as well, ask another super admin to click "Reset two-factor" and bind again at the next sign-in. You cannot reset your own.

## Changing a role, disabling and resetting a password {#role}

Change a role right in the role column; it takes effect at once and the person is signed out. "Disable", once confirmed, signs the account out at once and it can no longer sign in; "Enable" restores it. You cannot change your own role or disable yourself.

"Reset password" sets a new password for someone else; that person's existing sign-ins end at once. Whoever signs in with an initial or a reset password has to replace it before the console opens.

Change your own password with "Change my password"; afterwards you sign in again with the new one.

Only super admins can do these; changing your own password and regenerating your recovery codes is open to everyone.
