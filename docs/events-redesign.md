# Household Events redesign

## Mobile-first birthday setup

Approved on 27 December 2026. Open the [interactive Events mockup](mockups/events-birthday-settings.html) to try the import, settings, bulk review and Planner handoffs with sample data.

Events opens with Google Calendar, then Household defaults, People, Bulk edit, manual birthday entry and Holidays. Each action opens a focused screen. The landing page shows a settings summary and keeps the people picker inside People. The app uses its existing navigation and selected household chat throughout.

| Action | Location and return path |
| --- | --- |
| Find and import Google birthdays | **Events → Review birthday import**. Choose names and review what will be shared. **Edit defaults** returns to the selected names. **View birthdays in Planner** opens the month containing the first newly imported birthday, or the first synced birthday when there are no new ones. |
| Connect Google Calendar | **Events → Connect Google Calendar** for the shared chat owner, or **Settings → Google Calendar**. Consent started from Events returns to birthday import. |
| Refresh, pause or resume | **Events → Manage sync**. Resuming takes the owner through the current calendar selection. |
| Set the usual birthday tasks, timing and gift budget | **Events → Household defaults**. Each enabled task shows its reminder timing. The gift task also shows its budget. Saving opens Planner Reminders. When opened from import, saving returns to the import selection. |
| Edit one person, their date of birth or gift ideas | **Events → People → Choose a person**. Custom settings override individual fields and tasks. **Use household defaults** clears the overrides. Add a person without a birthday when you only want to save ideas. **View birthday in Planner** opens their date. |
| Change tasks or gift budgets for several people | **Events → Bulk edit → Choose people**. Search the list, select people, and check or uncheck the birthday tasks you want to change. **Varies by person** shows a mixed selection. Leaving that checkbox untouched preserves each person's setting. **Review changes** shows the actual changes per person, **Back to selection** keeps the draft, and **Apply changes** returns to Events with an undo action. |
| Add a birthday manually | **Events → Add a birthday manually**, or **People → Add birthday** for someone without a date. Saving opens that birthday's month in Planner. |
| Open or update an upcoming birthday | **Planner → Calendar → Open birthday**. Save notes and gift progress on the birthday. **Change birthday settings** and **Gift ideas** open the same person in Events. **Back to birthday** returns to that occurrence. **Back to Planner** restores the original calendar or task view. |
| Set a private advance notification or add work for this birthday | Open the birthday in Planner. **Advance notification** links to notification Settings. **Add linked task** opens the Planner task editor. The existing shortcuts for a gift or message are under **More birthday actions**. |
| Manage holidays | **Events → Holidays**, or open a holiday in Planner and choose **Edit holiday plan**. Saving from a holiday plan returns to that holiday. |
| Find birthday setup from another page | **Planner → Calendar sources → Manage birthdays** and **Settings → Google Calendar → Manage in Events** both open the Events landing page. |
| Find Events tasks and reminders | **Planner → Tasks** and **Planner → Reminders**. The Events settings page no longer repeats the work list. |

Household defaults, per-person settings and bulk edits all reconcile the open task plan for upcoming birthdays immediately. Future imports and annual birthdays use the person's effective settings. Completed tasks, gift progress and notes stay with their occurrence. Settings edits leave past occurrences alone.

The live Planner handoff uses the existing calendar and agenda rather than the compact sample list in the mockup. The import confirmation and holiday forms retain the existing sharing review and celebration options. All approved flows are in this increment. There is no later implementation increment for this mockup.

### Birthday task timing and budget

Approved on 27 December 2026. The [task settings mockup](mockups/birthday-task-reminder-timing.html)
shows reminder timing beside each enabled task. The gift budget sits on the gift task
and is visible in Planner Tasks, Reminders and task details. People can override
individual timings and the gift budget. Bulk gift budget changes use the same saved
settings. Saving adjusts the dates of existing open birthday tasks that inherit the
changed timing. New imports and annual birthdays use the saved settings. Completed
work and past birthdays stay with their occurrence. Reminders already triggered
keep their receipt.

The timing and budget controls move from the separate fields above the birthday
checklist into each task row. No part of this mockup is deferred.

### Birthday time zones

The [approved time zone mockup](mockups/birthday-time-zones.html) shows the
import handoff, bulk review and private reminder preview.

| Action | Location and return path |
| --- | --- |
| Import Google birthdays | **Events → Review birthday import**. After importing new people, **Set time zones for imported people** opens Bulk edit filtered to that batch. **Done** returns to Events, where **View birthdays in Planner** is available. |
| Set a city for several people | **Events → Bulk edit**. Open **Choose people**, select a city and review the changes. Applying a time-zone-only edit returns to the people list with **Undo bulk changes** so you can assign another group. **Show all people** clears the import filter. |
| Change one person's city or reminder | **Events → People** edits the saved city. **Reminder** in Bulk edit and **Birthday reminder** in People open the existing birthday plan. The plan replaces the advance-only checkbox with **Off**, **On their birthday**, and **Days before their birthday**, and shows the delivery time in both cities. |

Google all-day birthdays retain the calendar date. New people inherit the
household time zone until a city is saved, and the city belongs to the person
across syncs. Notifications use the household time zone for your delivery
clock because the app has one time zone per household. With a city
set, the scheduler counts days in that city's calendar and aims for 8 am in the
household, within 9 am to 6 pm in the birthday person's city. It otherwise uses
the first overlap between daytime hours, or 9 am in the person's city when the
windows do not overlap. All approved flows are part of this increment.

For a wider release, make the birthday time zone picker searchable worldwide
by city, region, or IANA time zone name. Use the same picker in People,
Birthday reminder, and Bulk edit, including the post-import shortcut. Review
the featured cities for a wider audience. The current shortcuts reflect the
household's family in Canada and the UK.

## Holiday preparation

The [approved interactive mockup](mockups/holiday-preparation.html) shows the
holiday editor, contact pickers, timing controls and task preview.

| Action | Location and return path |
| --- | --- |
| Choose holidays and how you celebrate | **Events → Holidays**. The celebration and activity checkboxes move into the selected holiday's editor. Save keeps the editor open. |
| Choose gift recipients and guests | **Buy gifts → Who do you buy gifts for?** and **Host a gathering → Who are you hosting?** use the searchable checklist from Events. The picker lists People from the current chat. Gifts create one Planner task per recipient. Hosting creates one task with the guest list in its details. |
| Plan a booking or visit | **Make a reservation** and **Visit or attend** each create one preparation task. |
| Change due dates | Open **Timing** under the relevant activity. Set the number of days before the holiday each year and optionally choose a specific date for the next occurrence. The task preview updates before saving. |
| Review or complete preparation | **View Planner tasks** opens the existing **Planner → Tasks** view. Open a holiday in Planner to see its linked steps and **Edit holiday plan**. Saving from an occurrence returns to that occurrence when it is still celebrated. **Add linked task** stays on the occurrence. |

The plan reuses contacts and lead times annually. Defaults are 14 days for gifts,
10 for hosting, 21 for reservations and 7 for visiting. One-time dates apply to
the selected occurrence. Changing an activity's timing updates its open tasks.
Removing a contact cancels that contact's open gift tasks. Completed tasks keep
their title, due date and status. Existing generic gift plans continue to work
until the holiday is configured with contact-based preparation.

The app uses the existing Planner workspace for the mockup's task view. All
holiday editor controls shown in the approved mockup are in this increment.

### Celebration dates and regional Father’s Day plans

The [approved celebration dates mockup](mockups/celebration-dates.html) shows
the occasion date below the task deadline and reminder in Planner. The occasion
date also appears in task details and reminder lists. A manually linked task,
such as a call, shows the same occasion date as the generated preparation tasks.

The existing `fathers-day` plan appears as **Australian Father’s Day** and keeps
its saved selections, dates, and task links. **Canadian Father’s Day** is a
separate opt-in plan with its own activities, contacts and timing. When setting
it up, move any Canadian recipients out of the Australian gift plan.

| Action | Location |
| --- | --- |
| Choose a celebration or edit preparation | **Events → Holidays** has a separate entry for each Father’s Day. |
| Check the celebration date and open the plan | **Planner → Tasks → Open the task row → Holiday plan**. In the live app the task row opens the existing detail dialog. |
| Schedule a call to Canada | Open the Canadian occurrence and choose **Add linked task → Custom schedule**. Enter the equivalent time in the household time zone. |

The mockup’s Toronto example illustrates a manually scheduled call. Automatic
conversion using the recipient’s city and annual call scheduling are later
increments. Household reminders continue to display in the household time zone.

Canada and Australia share the catalog’s celebration dates for New Year’s Day,
Western Easter Sunday, Mother’s Day, Christmas Day and Boxing Day. Father’s Day
is the third Sunday in June in Canada and the first Sunday in September in
Australia. The catalog uses the celebration dates, so substitute days off can
follow different local rules. See the [Canadian observance calendar](https://www.timeanddate.com/holidays/canada/2027)
and [Australian observance calendar](https://www.timeanddate.com/holidays/australia/2027).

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

### Family profile and Care

See [Family Care](family-care.md) for the approved mockup and implementation scope.

Propose a dedicated **Care** tab for profiles, preventive guidance, and
ongoing care. Planner shows bookings, appointment follow-ups and accepted
reminders. The Care tab owns profile-based suggestions and the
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
