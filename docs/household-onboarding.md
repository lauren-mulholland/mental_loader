# Account signup and household onboarding

The owner approved the [interactive household signup mockup](mockups/household-signup.html).
Use the same email and password signup for any account. A new account saves its offline
recovery code and lands on Get started until it creates or joins a household.

| Action | Location |
| --- | --- |
| Sign up | Sign in → Create an account. Save the recovery code before continuing. |
| Create a household | Get started → Create a household. Choose a name and timezone. Setup assigns the creator the owner role and opens Planner. Accounts with a household can create another from Settings. |
| Invite a signed-up person | Settings → Household → Invite by email address. The owner copies a private, single-use link and shares it with the intended person. Links expire after seven days and can be revoked from the same panel. |
| Join as a member | Open the invitation link and sign in as the intended account, or paste it into Join a household. Confirm the household before joining. |
| Switch households | Choose a household by name at sign-in or use Switch household while signed in. Planner loads the selected household. Device notification subscriptions follow the scoped browser session. |
| Manage chat access | Assistant → Manage participants is still the control for sharing a private chat. A household invitation grants membership and access to shared records. |
| Recover or sign out | The existing recovery and sign-out actions remain available. Local and older operator-provisioned accounts retain the access-code fallback. |

A first account and household can be created on an empty database. A new owner can also start
on the existing deployment without inheriting another household's records. SSO, automated email
delivery and provisioning agent runtimes or reminder triggers for new households are later
increments. Invitation links are bound to the intended account and should be shared privately.
