# Planner, tasks and reminders

The product direction agreed on 3 December 2026 gives every list its own
reminder defaults and brings work from across the app into **Planner**. The
approved mockups below are the reference for the implementation and review.

| Mockup | What to try |
| --- | --- |
| [Planner and appointment follow-ups](mockups/appointment-follow-ups.html) | Choose Calendar, Tasks or Reminders. Calendar shows events and task deadlines with a symbol for each. Open the Christmas gift checklist, set a list default, snooze a reminder, or review an appointment suggestion. |
| [Events birthday settings](mockups/events-birthday-settings.html) | Import birthdays, change household or person settings, make a bulk edit and follow the result into Planner. |
| [Family Care](mockups/family-care.html) | Open the private skin-check task or turn a suggestion into a task with a reminder. |
| [Add Care profile](mockups/care-add-profile.html) | Add a profile and create a task using the Health list’s reminder defaults. |
| [Care profile details](mockups/care-profile-details.html) | Start a private refill task with the estimated supply end date as its draft deadline. |
| [Care supply and Planner calendar](mockups/care-supply-and-planner.html) | Answer three supply questions, log multiple repeats, and open tasks from their due dates or next reminders in Month and Agenda. |
| [Care refill tasks](mockups/care-refill-flow.html) | Create a refill task from Medications or Suggested follow-ups, then open it from the medication or task row. |
| [Consistent task controls](mockups/consistent-task-controls.html) | Switch between category tabs and Planner, compare task defaults, and filter by list in Planner. |
| [Mobile calendar and task list](mockups/planner-mobile.html) | Switch between Tasks and Calendar, expand Later and a month, filter a list, open a task, or move between months and Agenda. |

The previews share sample records in browser storage when served from the
same local origin. From the project directory, run
`python3 -m http.server 8000 --bind 127.0.0.1 --directory docs/mockups` and open
`http://127.0.0.1:8000/appointment-follow-ups.html`. The sample calendar starts
on 8 December 2026. Use a fresh browser profile for a fresh set of sample data.

## Records and actions

| Record | How it behaves |
| --- | --- |
| Event | A dated occurrence such as a birthday, holiday or appointment. Tasks may link to an event and have their own earlier deadlines. |
| Task | An outcome in a list with an optional due date, person and checklist. A checklist item can become a linked task when it needs its own deadline or reminders. |
| Reminder | A schedule attached to a task. Set a first date and time, then choose once, daily, weekly or monthly. A task can have multiple reminders. Marking a task done or cancelling it stops its reminders. Stopping one reminder leaves the task and its other reminders open. |
| List defaults | New tasks start with the list's configured schedule. A first reminder can be relative to the due date or the date the task is added. A due-date rule prompts for a first date when the deadline is blank. Each task can replace or skip the inherited schedule. |
| Person | Events → People owns birthday details, gift notes and occasion defaults. Selecting a person on an ordinary task uses the list default. Starting a birthday task from a person uses their occasion timing. Care records have private profile links. |

Snooze offers one hour, the next day, or a specific date and time. A snooze
covers intervening alerts from its schedule. The schedule resumes at its next
regular occurrence after the snoozed alert. Task deadlines stay independent.

The Christmas example uses 25 December for the event, 21 December for the
task deadline, and a first reminder on 1 December. The preview illustrates
weekly nudges through the deadline and a final check on the due date. The gift
checklist tracks progress by recipient. Ordinary tasks can use the same pattern
in any list.

## Where actions move

| Existing action | Proposed location |
| --- | --- |
| Month, Agenda and event details | **Planner → Calendar** shows events (●), open task deadlines (◇), and the next reminders for open tasks without deadlines (◈) in Month and Agenda. Task entries open the existing task detail. |
| Add an event | **Planner → Calendar → Add event**. |
| Upcoming reminders | **Planner → Reminders**, with each task’s next reminder also available under **Tasks**. |
| Add reminder | **Planner → Reminders → Add reminder** attaches a schedule to a task. **Add task** in any list can save the task and its initial reminder together. |
| Tick off a reminder | **Open task → Mark done** completes the work. **Dismiss alert**, **Snooze**, and **Stop reminder** act on the alert or schedule. |
| Add an occasion-related reminder | **Planner → Calendar → Open event → Add linked task**. A person’s saved birthday defaults are available under **Events → People**. |
| Add a birthday, configure holidays, edit people, save gift ideas or manage calendar sync | **Events → People**, **Holidays**, and **Calendar sources**. Bulk gift budgets live in **People**. |
| Review appointment follow-ups or confirm a booking match | **Planner → Calendar → Suggested follow-ups**. Accepting creates a private task. Confirming a match completes the existing booking task. |
| Set a reminder from a Care suggestion or medication estimate | **Care → Add private task**, with the task and reminder also available to the owner in **Planner**. The estimate supplies a draft due date. |

### Shared task controls

The [approved task controls mockup](mockups/consistent-task-controls.html)
uses the Care layout in Meals, Shopping, and Stock & supplies. Switch between
**Tasks** and **Reminders** inside each category. **Add task** and **Add
reminder** sit beside the heading. A task starts in that category’s default
list, and its reminder follows the list settings selected in the editor.

In category panels, **Options** holds **New list** and **Open Planner**.
**Open Planner** opens the corresponding Tasks or Reminders view. In Planner,
the list filter is visible in both views. On **Tasks**, **Options** holds
**New list** and shows **List reminder defaults** when a list is selected.
The shared view switch also covers **Calendar**. Tap a reminder row to open
its task and use **Snooze**, **Edit reminder**, or **Stop reminder** there.

The preview uses abbreviated editors and a sample Calendar view. Meal
planning, shopping items, and stock records sit outside these task controls
and are planned for later increments.

## Implementation and product review

| Flow | Review result |
| --- | --- |
| Calendar | **Add event** sits next to the Calendar heading. Month and Agenda use ● for events, ◇ for open task deadlines and ◈ for the next reminder of an open task without a deadline. Month displays each kind of mark present on a date. All scheduled reminders are available under **Reminders**. |
| Tasks and lists | Tasks created in Events, Care, and category lists appear in Planner. The editor previews the list default, with options to use a custom schedule or skip the reminder. Task detail supports checklist items and the approved **Give its own deadline** action. Completing the linked task ticks off its parent item. |
| Reminders | A task can have multiple schedules. Snooze offers one hour, the next day, or a date and time. Stopping a schedule leaves the task open. Completing or cancelling a task stops its schedules and cancels pending deliveries. |
| Events and People | Birthday details, individual gift and message defaults, holiday preferences, and calendar sources are in Events. Birthday tasks inherit the person’s occasion timing. Ordinary tasks keep their list schedule when a person is selected. |
| Care and appointments | Care profiles show private tasks and reminders. Medication tasks can start with the estimated supply end date. Accepting a recheck creates a private task, and confirming an appointment match completes its booking task. |

The review used temporary households in Chrome at 1240, 390, and 320 pixels.
It covered event entry, mixed symbols, list defaults, one-time and repeated
schedules, custom snooze, checklist promotion, individual birthday timing,
and private Care tasks. Backend regression checks run the scheduler without
live push or Google credentials.

Migration 013 adds Planner tables. Existing birthday, holiday, and
Assistant reminders retain their records, dates, and visibility. Planner
shows them as open work with their existing one-time reminder. Calendar shows
that schedule as a task reminder while it is active. The encrypted backup restore
path accepts snapshots from immediately before migration 013.

Planner can save a local event. Writing events to Google is a later increment,
and existing imported Google appointments use read-only sync. The category
mockups show where task lists sit in Meals, Shopping, and Stock & supplies.
Each category’s separate planning features remain future work.

## Google Calendar setup

The [approved calendar setup mockup](mockups/google-calendar-setup.html) shows
the first-time flow from Planner, the calendar checklist, and private calendar
events in the agenda. Settings links into the same setup after connecting.
Planner's **Calendar sources** takes over choosing, changing, refreshing, and
stopping appointment sync from the Events settings. Settings keeps the account
disconnect action. The primary-calendar preview in Settings gives way to the
Planner agenda and its source labels.

The current selection opens checked. Adding calendars preserves saved copies
from existing sources, and removing one hides only that source's events and
follow-up suggestions. Saved private tasks and reminders stay. Each calendar
shows its last successful sync. **Sync now** refreshes the selection and the
background check considers each source due after 30 minutes. **Open Planner
agenda** goes to the month of the first upcoming synced event.

Events exposes **Google Calendar birthdays** directly to the calendar owner in
a shared chat. It uses the same account connection and asks whom to include
after sign-in. Shared birthday selection, manual resync, and pausing weekly
refresh stay in Events. Google-typed birthdays continue to come from the
primary calendar; private appointment sync uses ordinary events from the
selected calendars.

The prototype shows sample events, simulated Google consent, and a simplified
agenda. The live flow uses the existing Planner calendar and Google
authorization. Selecting calendars across multiple Google accounts and writing
events back to Google are outside this increment.

The acceptance check used an isolated database and simulated Google responses
at 1440px desktop and 390px mobile. It exercised first-time connection,
returning to the correct setup, changing the selection, restoring it after
reload, manual refresh, empty calendars, stopping sync, and separate birthday
review. The server regression test covers existing single-calendar data and
one source failing while another refreshes.

## Birthday import and calendar handoffs

See [Mobile-first birthday setup](events-redesign.md#mobile-first-birthday-setup) for
the approved flow between Planner, Events and Settings.

**Advance notification** is a private opt-in on the birthday plan. Import leaves it off.
The notification opens the birthday plan. Planner lists the birthday and its task
deadlines, and Tasks and Reminders show the work and scheduled task alerts.

Migration 016 retires automatic heads-up tasks and cancels their pending
deliveries. The private setting follows the person across annual occurrences. The existing
notification worker sends it once per active device on its scheduled
household date, with the same retry policy as task reminders. Tapping
opens the birthday plan, where milestone ages remain visible. The preview
shows the same generic text as live push. The person's details stay inside
the signed-in app.

A heads-up is skipped if its scheduled date has passed, if the user opted
in after its scheduled time, or if a birthday action reminder already falls
on the same day. Existing AI gift suggestions run from gift preparation tasks.

## Mobile calendar and task list

In the [approved mockup](mockups/planner-mobile.html), narrow calendars put
**Calendar sources** and **Add event** together under the Calendar heading.
The month arrows sit together beside **Today**. **Month** and **Agenda**
remain next to each other below the month navigation on mobile.

**Tasks** opens on **Today & overdue**, **Next 7 days**, and **No date**,
showing the sections that have work. The earlier of the task deadline and
its next reminder determines where it appears, using the household time zone.
**Later** starts collapsed and opens to collapsed month groups with counts.
Dates sit beneath task titles. Generated birthday dates appear as occasion
details.

The task row opens the existing task detail in place of the separate **Open
task** button. **Add task** stays in the header. The list picker and **New
list** share a row, with **List reminder defaults** below when a list is
selected. **Completed and cancelled tasks** stays below the open work.

Both approved changes are in this increment. The sample editors and calendar
sources in the preview use in-memory data. The app uses the existing editors,
reminder actions, and Google Calendar setup.

Chrome checks at 1440px, 390px, and 320px covered month navigation, switching
to Agenda, the calendar action row, and opening the event editor. The task
checks covered overdue and undated work, a reminder in the seven-day window,
collapsed future months, list filtering, and completing a task from its row.

### Due-date reminders

The user approved the [due-date reminder mockup](mockups/due-date-reminder.html)
with two independent checkboxes. **Remind me on the due date** is on by
default for new dated tasks and dose plans. **Remind me before the due date**
opens an earlier date when selected. The editor previews the notification
dates. Turning both off saves the task without a notification or stops an
existing reminder. The due-date notification follows changes to the task date.

**Add reminder** and **Edit reminder** use this control for dated tasks.
The task editor defaults to due-date reminders when a future date is entered.
List defaults and custom recurring schedules remain available in the
reminder mode picker. Undated tasks and existing schedules retain their
saved behaviour. Booking reminders still use the booking lead-time editor.
Custom schedules cover recurring alerts and dates after the task is due.
