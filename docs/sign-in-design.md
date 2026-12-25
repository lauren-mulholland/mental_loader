# Email and password sign-in

The owner approved the [interactive sign-in mockup](mockups/email-sign-in.html) on
25 December 2026. Mental Loader opens with Email address, Password and Sign in.
The password field offers Show and Hide. Accounts in multiple households pick a
household by name after their credentials are verified. The standard sign-in has
no ID field.

## Existing actions

| Action | Location |
| --- | --- |
| Sign in with an existing personal code | Use an access code on the sign-in screen. Existing accounts use this once to reach Settings and set up email sign-in. The code stops working as a sign-in credential after setup. Local household-code environments can still use this entry point. |
| Set up email sign-in | Settings → Your account → Set up email sign-in. Confirm the current personal code and choose an email and password on the same account. Save the recovery code shown after setup and sign back in. |
| Recover access | Forgot password? opens the recovery form. Enter the account email, saved offline recovery code and a new password. Save the replacement recovery code before returning to sign-in. Accounts awaiting setup can still recover under Use an access code. |
| Replace legacy codes | Settings → Your account → Replace sign-in and recovery codes remains available until email sign-in is configured. |
| Sign out | The existing navigation action. |

The approved mockup covers sign-in, invalid credentials, password visibility and
the reset form. Production setup and reset show a newly issued recovery code
once. Household membership and data stay on the existing account.

SSO is a later increment. Email delivery for password resets and public
self-registration are outside the personal pilot. Complete desktop and mobile
verification of sign-in, setup and recovery before deployment.
