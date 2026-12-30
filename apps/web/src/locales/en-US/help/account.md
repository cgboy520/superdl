## Signing up and signing in {#sign-in}

Signing up and signing in are one step: log in with a verification code and an unregistered account is created for you, no password needed. Sites in mainland China sign up by phone number or email, other sites by email. You can bind the other contact later in [Account settings]({{console}}/settings).

- **Code**: receive a verification code on your phone number or email. "Account not found" means no account uses that contact: try the one you signed up with.
- **Password**: set one first in [Account settings]({{console}}/settings), at least 12 characters. If you forget it, choose **Forgot password?** on the login page and set a new one with a code.
- **Tenant member sign-in**: for an account a tenant created for you. Choose it on the login page and enter the tenant code, username and password. If you forget the password, ask a tenant admin to reset it.

## Identity verification {#real-name}

Some sites must verify your identity before you can top up or create resources. Enter your name and ID number in [Account settings]({{console}}/settings), scan the QR code on the page with your phone and finish the face scan there. An account without a phone number may be asked to bind one first.

- The QR code stays valid for 10 minutes; once it expires, click it to refresh.
- The data is used for the check only, and the ID number is stored masked (first 3 and last 4 characters). Once verified, the same page shows your name, the masked number and the time.
- One identity can verify a limited number of accounts.
- People under 14 cannot verify an identity.
- Member accounts created by a tenant need no verification.

## Phone number and email {#contact}

Bind or change them in [Account settings]({{console}}/settings) by entering the code sent to the new number or address. Notices such as low balance and upcoming expiry arrive in the app; text messages carry verification codes only.

## Password and sessions {#sessions}

- After a password change, other devices must sign in again.
- **Log out of all devices** is for a lost phone or an account that may be compromised.
- A session lasts 7 days at most; after that you sign in again.

## SSH keys {#ssh-keys}

ed25519, rsa and ecdsa public keys are accepted, up to 50 per account. See [Connecting](connect.md#keys) for when a key takes effect.

## Deleting your account {#delete}

Request it in [Account settings]({{console}}/settings). You give a reason and enter the verification code sent to your account's phone number or email.

- First release every instance, delete every data disk and bring the balance to zero (you can request a refund).
- If you own a tenant that still has other members, transfer ownership or dissolve it first.
- A 7-day cooling-off period follows, and you can cancel at any time during it. After that the platform reviews and carries out the request.
- Your phone number, email, verified name and ID number are then erased for good. Bills and transactions are kept as the law requires, and a one-way hash of the ID number is kept to enforce the limit on accounts per identity.

## Acceptable use {#acceptable-use}

Instances must not be used for crypto mining or other prohibited purposes. An account that does so is suspended without a refund; see the Terms of Service.
