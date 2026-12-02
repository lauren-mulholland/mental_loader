# Household Events redesign

See [Planner, tasks and reminders](planner-design.md) for the current mockup
revision, where Planner holds the calendar and follow-ups and Events holds
people, holidays and calendar setup. The notes below describe the earlier
Events layout and the implemented appointment workflow.

The user approved the [interactive desktop and mobile mockup](mockups/household-events.html)
on 1 December 2026. Open the HTML file in a browser and use the Desktop and
Mobile buttons to preview both layouts. The sample calendar, actions, and sync
controls run locally inside the mockup.

Events is the household calendar. It starts with the current month and the next
reminders. On desktop, reminders sit beside the calendar. On narrow screens,
the first few reminders sit below the calendar controls and above the month.
Choose a date or use Agenda to find an event, then open its details.

| Action | Approved location |
| --- | --- |
| Add an appointment or a birthday | **Add event** |
| See prep and standalone reminders | **Upcoming reminders** |
| Review a birthday or holiday plan | Open the event from the calendar or agenda |
| Choose whose Google birthdays to sync, resync, or pause weekly sync | **Manage calendar sources** |
| Change people defaults or holiday preferences, save a gift idea, or edit gift settings in bulk | **Planning settings** |

The first implementation increment reorganized the calendar, reminders, and
planning actions using the existing conversation permissions. The approved
mockup also showed a manual appointment form with **Only me** as the default
visibility and an option to share the appointment with the household. The
newer direction below starts with appointments already booked in Google.

## Dedicated appointments calendar and follow-ups

The user approved the [interactive appointment follow-ups mockup](mockups/appointment-follow-ups.html)
on 2 December 2026. The appointments workflow starts with a read-only sync of one Google
calendar the user designates for appointments. Google holds the bookings.
Mental Loader holds reminders to book, prepare for, or follow up on them.

**Suggested follow-ups** sits below Upcoming reminders on desktop and below the
calendar on mobile. The agent can
use an opted-in family or pet profile, the selected calendar, and confirmed
provider instructions or relevant official schedules. Each suggestion shows
its source and why it appeared. Calendar history can suggest a booking match or
a reason to check a health record. The user confirms what happened and chooses
whether to set a reminder. The booking reminder date and the appointment or
recheck window are separate, and suggestions are private by default.

### First implementation

Under **Manage calendar sources**, choose one Google appointments calendar.
Accounts using the previous Google consent may need to reconnect to grant
read-only access to the calendar list. Mental Loader reads 90 days of history
and 366 days ahead. It refreshes through the existing reminder tick when
available and while Events is open. Appointments and suggested follow-ups are
visible only to the connected account in Mental Loader. Stopping sync removes
the appointment snapshot and its suggestions. Accepted reminders remain.

The first rules surface a potential booking match for a reminder created by
the signed-in user and a recheck prompt after a recent event with “vet” or
“veterinary” in its title. Confirming a match completes the booking reminder.
For vet rechecks, the user records the month given by the vet and chooses a
separate booking reminder date. Accepted rechecks use the existing notification
delivery and appear as personal reminders.

The Events review removed delivery codes and the model-status badge from the
landing page, kept one birthday entry point, and made the current calendar
date distinct from the selected date. The product keeps **Add birthday** as
its manual entry point for this read-only increment. The live mobile
navigation still takes more room than the compact mockup because it includes
category navigation and conversation switching.

The app follows the system colour scheme and uses the light and dark palettes
from the approved mockups. Their Desktop preview still reflows when the
available width is narrow. Compare the app and mockup at the same width and
colour scheme. Events uses the mockup's month controls, calendar and reminder
styling, and **Add reminder** dialog. It retains the actual household or private
chat label, the shared app navigation, and the **Add birthday** entry point.

### Family profile and Care

See [Family Care](family-care.md) for the approved mockup and implementation scope.

Propose a dedicated **Care** tab for profiles, preventive guidance, and
ongoing care. Events continues to show bookings, appointment follow-ups and
accepted reminders. The Care tab owns profile-based suggestions and the
conditions and medication records that support them.

Provide a private **Family profile** within Care. Start with
**Me** and allow entries for other adults, children and pets. Ask for a name
or nickname, age or date of birth, and region. For pets, capture species and
optional breed or lifestyle details. Let the user add a calendar alias so
bookings can be matched to the right profile.

Offer one account-level setting to check **all applicable preventive care**
across profiles. Enable it for this workflow after the user agrees to use the
private profile for suggestions. Individuals can be paused. Use current
Australian health guidance and relevant veterinary sources to assess which
checks apply to the age, region and profile. The review list can include
screening, skin checks, relevant blood tests, vaccines and routine vet care.
Show what triggered each suggestion, which source was used, and any missing
detail needed to tell whether it applies. A calendar entry is evidence of a
booking. Record completion separately using information the user confirms.

Ask each person or pet about existing conditions, current medications, and
instructions from their GP, specialist or vet. Allow **None** and **Not sure**.
Track the recorded medication, optional prescribed instructions, refill date,
review date and provider-directed monitoring. Use explicit provider instructions
to track agreed follow-ups. If clinical timing is unclear, create a suggestion
to check with the provider. Leave prescribing and dose changes to the provider.

Keep conditions and medications separate from shared birthday data. Make saved
entries editable and removable.

## Future capability: add calendar events from email

Let the user connect an inbox and opt in to event detection. When a child's
daycare sends details for an upcoming event, the agent can draft an event and
ask whether to add it to the designated Google appointments calendar. Show the
source message, title, date and time, location when available, and destination
calendar in the review. The user can edit the draft, dismiss it, or approve the
calendar write. Ask the user to resolve ambiguous details and surface possible
duplicates before adding an event. If the message contains a change to an
existing event, propose an update for review.

Calendar write access is a separate opt-in from the read-only sync. Approval
applies to the proposed event and destination calendar. Keep the message and
draft private, and write only the reviewed event fields. Show who can see
events on the destination calendar before confirmation. This is a later
increment after read-only appointment sync and follow-up suggestions.

For future UI changes, agree on a mockup before editing the live interface.
Save the approved version alongside the design notes and use it to verify the
desktop and mobile implementation.
