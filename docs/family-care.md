# Family Care

See [Planner, tasks and reminders](planner-design.md) for the current mockup
revision. Care shows its tasks and reminders in context and consolidates them
in Planner. The notes below describe the earlier layout and implementation.

The user approved the [interactive Care mockup](mockups/family-care.html) on
2 December 2026. The **Care** tab is the private home for family profiles and
ongoing care. **Events** remains the calendar for booked appointments and the
list of accepted reminders.

Add yourself, family members and pets. Start with a name, date of
birth and guidance location. Pets also have species and optional breed or lifestyle
details. A calendar name or alias helps relate bookings to the right profile.
Record known conditions, prescribed medication instructions, refills and the
monitoring or reviews a GP, specialist or vet recommended. Users can edit and
delete their profiles.

Use one setting to turn on **all applicable preventive suggestions**. The app
shows which guidance informed each suggestion and what to confirm. A calendar
match helps find a potential booking. A confirmed visit, record or care plan
provides the basis for recording completion or a specific interval.

The first implementation uses curated Australian health and relevant veterinary
sources. It covers breast and bowel screening prompts, skin and cardiovascular
risk reviews, selected childhood, school-age and older-adult immunisation
prompts, routine dog and cat care, and user-entered refill and provider review
dates. The catalogue uses the
[Australian childhood immunisation schedule](https://www.health.gov.au/childhood-immunisation/immunisation-schedule),
[RACGP preventive care guidelines](https://www.racgp.org.au/clinical-resources/clinical-guidelines/key-racgp-guidelines/view-all-racgp-guidelines),
and [WSAVA vaccination guidance](https://wsava.org/Global-Guidelines/Vaccination-Guidelines/)
among its sources. It evaluates those curated rules when Care is opened.
The set of supported rules will grow. Where eligibility, test choice or care
timing needs professional judgment, the suggestion is a prompt to check with
the provider. Medication instructions are saved as supplied.

### Profile and medication tracking revision

The user approved the [updated profile and refill mockup](mockups/care-profile-details.html)
on 2 December 2026, with date of birth as the sole age input. Existing age-only
records remain readable until a birth date is entered.

Guidance country drives a linked ISO subdivision dropdown. Care saves any
supported country or subdivision as a preference. The human guideline catalogue
still uses Australian guidance. The selected state or territory is saved for a
future local catalogue, and Canadian human guidance is pending. The dropdowns
use the ISO country and subdivision data distributed by
[pycountry](https://github.com/pycountry/pycountry).

The [approved supply and Planner mockup](mockups/care-supply-and-planner.html)
reduces **Supply and repeats** to days covered by one repeat, days left in the
current supply, and repeats left outside that supply. Counts can stay unknown.
Care estimates the supply end date from the household date and shows the next
step. Existing estimates and repeat counts prefill the new fields when known.

**Log a collection** stays in the medication editor and now opens a quantity
field below the estimate. Enter one or more repeats to add those days to the
current supply and subtract the quantity from the repeats left, when known.
Enter a new prescription's starting quantities directly in **Supply and
repeats**. **Save profile** applies the draft. Recalculating reminders the user
has already scheduled is a later increment.

At zero repeats the form shows **Plan a prescription renewal**. After save,
the renewal appears under **Suggested follow-ups**. The estimated supply end
is shown when known, and the user can choose a private reminder date. Existing
manually saved refill dates supply the starting estimate. Earlier medication
review details remain in the saved record and in the
Care MCP interface. Existing reminders the user set and condition reviews
continue through their established flows.

### Medication follow-up and Care tasks

The user approved the [interactive refill flow](mockups/care-refill-flow.html)
on 28 December 2026 with the list filter removed from Care. The panel shows
the selected profile’s tasks and reminders. **Tasks** and **Reminders** share
a compact switch. **Add task** or **Add reminder** sits by the panel heading.
Tap a task or reminder row to open its task. **Snooze**, **Edit reminder**, and
**Stop reminder** are in the task’s Reminders section.

**New list** and **Open Planner** are under **Options**. Use Planner to filter
by list or edit list reminder defaults. The task editor still lets you choose
a private Health list.

**Add refill task** and **Add renewal task** use the same draft as **Review →
Add private task**. Saving links the task to that supply cycle and clears its
suggestion. The medication row shows **View task** while the task is open.
Cancelling the task brings the suggestion back for that cycle. Completing it
clears the suggestion for the cycle. For older tasks created from the
medication row, Care recognises a unique match on profile, original title and
due date. Changes to an older task’s title or due date can prevent a match.

The preview uses sample data and abbreviated dialogs. Automatic updates to
scheduled reminders when medication supply or prescription details change
remain a later increment.

### Adding the first profile

The [approved Add profile mockup](mockups/care-add-profile.html) shows one
**Add profile** action in the empty state. The old **Add me** action opened the
same editor. Choose **Me**, **Family member**, or **Pet** using the profile type
field. After the first save, Family profiles appears
and **Add profile** moves to the page header. Cancel returns focus to the action
that opened the editor. Deleting the last profile restores the empty state.

The live screen uses the app's existing typography, controls and full editor.
The mockup abbreviates the optional details and saved profile to illustrate
the add flow. The review checked the live flow at desktop and mobile widths,
including button size and styling, keyboard focus, save and reload, and the
return to the empty state after deleting the last profile.

### Age-based family profiles

The user approved the [age-based profile mockup](mockups/care-age-based-profiles.html)
on 28 December 2026. In the editor, **Family member** replaces **Adult family
member** and **Child**. The date of birth field shows the calculated age as
soon as a valid date is entered. The roster shows **Child** before 18 and
**Adult** from 18, using a previously recorded age when available. A profile
without either age input shows **Family member**.

Childhood vaccination suggestions use age even when a saved profile still
has the old **Adult** type. The change applies when Care is opened. **Add
profile**, **Edit profile**, **Save profile**, **Cancel**, and **Delete profile**
stay in their existing locations. The mockup focuses on the type and age
fields. The live editor also includes the guidance location, calendar alias,
conditions, and medications. NSW Blue Book health checks and annual influenza
reminders are separate catalogue work for a later increment.

### Privacy and reminders

Profiles are encrypted and visible only to the signed-in account that added
them. Local development uses the existing `SECRET_KEY_PATH` app key. Care
uses the existing personal reminder delivery path. Suggested care
appears for review before a reminder is created. Notification and Events
reminder titles can stay generic while the private Care record holds details.
Email-to-calendar and Google Calendar writes are separate future work.

### Routine care history

The user approved the [interactive routine care mockup](mockups/routine-care.html).

Let people record completed care from **Already done** on a suggested follow-up
or **Log care** in the profile's routine care history. Both open the same form.
After entering the basic details for a new profile, people can also add recent
care before saving. Profile creation works with every care field blank.

Record the service, an exact date or approximate month when known, and optional
details such as the vaccine name or dental procedure. Keep the next date
optional and distinguish a provider's date from a reminder to check with them.
Logging one vaccine or dental visit resolves only the matching suggestion.
Related care remains available to review, and a calendar booking can prompt a
check-in without counting as a completed visit.

The first increment supports veterinary wellness visits, vaccinations,
dental care and parasite prevention. For people, support routine health checks,
vaccinations, dental care, eye exams, hearing checks and preventive screenings.
Both can use a custom entry. **Review** stays on Suggested follow-ups, and
**Add private task** and **Dismiss** stay inside Review. For routine suggestions,
**Already done** replaces **Already handled** in Review and is also available
from the suggestion row. Other follow-ups keep their existing actions. **Log
care** sits in the new Routine care section and in **Recent routine care** when
adding a profile. **Set follow-up** is available for a saved record with no follow-up
plan. History is private to the profile owner and reminders require an explicit
choice.

Give each record one category and an optional service name. Use **Dental**,
**Eye care**, **Health checks** (or **Vet checks** for pets), **Vaccinations**,
**Screening**, **Hearing**, **Parasite prevention** for pets, and **Other** where
applicable. Under **Other**, ask for the service name. In **Routine care**, show
the category with the service and filter the history by category. Show all
entries by default, newest completion first, with unknown dates after dated
entries. The filter applies to history so pending follow-ups stay visible.
**Already done** preselects the category and links that specific suggestion.
For independently logged entries, match the actual service or vaccine when
known. Treat a category alone as context and ask for confirmation if it is
unclear which suggestion the entry addresses.

The existing guidance catalogue uses the profile's country for Australian
human checks and the saved species for dog and cat prompts. Routine history
and provider-confirmed dates work in any location. User-entered dates take
priority, and history can prompt a provider timing check when preventive
suggestions are enabled. Changing the guidance location preserves history and
confirmed dates.

### Known follow-up timing

The user approved the [optional follow-up mockup](mockups/known-care-follow-up.html).
The date, provider check and private reminder controls now sit inside
**Follow-up · Optional**, collapsed when logging care and open when choosing
**Set follow-up** from a saved record. Add a provider's date or an interval in
months from the visit. An exact visit date gives an exact follow-up date. When
the destination month is shorter, use its last day. An approximate visit month
gives an approximate follow-up month. If the visit date is unknown, keep the
provider's interval on record. To opt into a private reminder, use a specific
future date.

The suggested follow-up uses the provider's plan when supplied. When no plan is
recorded and preventive suggestions are enabled, reuse applicable guidance for
a known service or an explicitly linked suggestion. Ask the provider about
timing when the catalogue does not cover the service. The guidance prompt does
not schedule a reminder.

Later increments can expand regional and subdivision guidance with source
versions, add confirmation after a booked visit, and support editing a saved
care entry, adding a missing visit date to a saved interval, and rescheduling a
reminder. Complex care needs its own workflow for ongoing conditions,
multi-visit plans, tests and results, referrals, and provider-directed follow-ups.

### Suggestions based on completed care

The user approved the [vaccination follow-up mockup](mockups/care-vaccination-follow-ups.html)
on 31 December 2026. Care uses the child's age, saved guidance country and
recognisable completed vaccination milestones to show one next routine milestone
from the Australian or New Zealand national schedule. An open plan on the matched
visit takes priority. If timing or history needs clarification, Care can offer a
record review. A review links to the source and asks the user to confirm timing
before booking. Care uses the recorded visit as evidence for the next milestone.

**Review**, **Already done**, **Add private task**, **Already booked** and
**Dismiss** use their existing locations in Suggestions. **Already done** fills
in the recognised milestone name when opening the log form. **Set follow-up**
and **Edit** stay on the original Care history rows. The mockup's sample country
selector demonstrates the two schedules. The live setting stays in **Edit profile**.

For dogs and cats, suggestions use age, recorded wellness visits, vaccine
history and active plans. A young pet can get a single review of its vaccine
series. A routine vet check can resurface around the next annual review when
there is a dated wellness visit and no open plan. For supported Australian
screening programs, a recent dated screen can defer the timing suggestion until
the next routine review window. Unrelated screenings and provider-led care can
still be shown independently.

Subdivision-specific schedules, other countries and species, school-age New
Zealand milestones, seasonal programmes and catch-up planning are later
increments. Manual follow-ups work across all Care profiles.

### AI suggestions and automatic refresh

The user approved the [AI suggestions refresh mockup](mockups/care-ai-refresh.html)
on 31 December 2026. **Enable AI suggestions** is in the selected profile’s
Suggestions section. It opens a consent dialog naming the configured model
provider and the health information Care may send. The **Enable AI suggestions**
button is the opt-in for automatic reviews on that profile. The dialog explains
that model suggestions can be incomplete or wrong and asks the user to confirm
care and timing with a provider. After enabling, **AI settings** in the profile
header lets the user turn off future reviews. Built-in preventive checks apply
to profiles without AI suggestions enabled.

**Refresh** stays in Suggestions and can request a fresh AI review. Care also
queues a review when relevant profile details, Care history, tests, Care
appointments or profile-linked follow-up plans change. A queue entry is saved
with the Care change, so the app can run it after the user leaves the screen.
Short bursts of changes are combined. Results are accepted only for the current
snapshot and consent. When a review finds nothing new, Suggestions confirms
that the AI review completed and found no new suggestions based on the Care
records. A failed review offers **Refresh** to retry.

Suggestions focus on care the user can act on. Care compares named childhood
vaccination visits against the supported national schedule, then offers a
booking suggestion with approximate timing when the next milestone is close
and there is no matching plan. An applicable public schedule supplies the
timing. A recorded provider date still takes priority. An empty review is a
successful outcome. The model only adds an action when the visit text supports
an outstanding next step with a concrete benefit and there is no existing plan.
Generic reminders to research timing, speculative reviews and medication
review suggestions are omitted. Existing bookings, tasks and provider
follow-ups cover the matching work.

**Review** opens the suggested next step and its evidence. **Set follow-up**
stays on eligible history rows and is also available in Review when the model
suggests a follow-up on a specific record. Following the evidence, recording
care, scheduling and dismissing still use the existing app actions.
Provider dates, reminders and tracked medication, test and condition prompts
continue to come from app records.

AI suggestions use a dedicated Chat Completions endpoint configured with
`CARE_AI_BASE_URL`, `CARE_AI_API_KEY` and `CARE_AI_MODEL`. The default URL is
`https://api.openai.com/v1`. The endpoint must support JSON object responses.
The app requests no provider-side storage using `store: false`. Provider
retention is governed by the configured service. The request omits account IDs,
profile-name and birth-date fields, clinician instructions, medication dosages
and calendar locations. It includes relevant clinical record labels and
dates, so provider access requires the profile opt-in. The review has no tools
and runs outside the Assistant’s chat history. Cached suggestions and review
metadata are held in encrypted Care storage. Restored backups require the user
to enable AI suggestions again before a review can run.

This increment covers saved Care data, including the linked plans and
appointments the user recorded in the app. Using unreviewed external calendar
entries, live research across more regional sources and scheduled reviews
based solely on elapsed time are later increments.

### Assistant access and future appointment check-ins

The personal Assistant can use [Care MCP](mcp-application-interface.md#care-mcp)
to record medications and planned or completed tests after the user supplies
the details. The tool returns a receipt with the saved record and a link to
Care. Medications appear in the medication list. Open test follow-ups appear
under Suggested follow-ups. The tools also list recorded tests, including
completed tests. Shared household Assistant sessions have no Care access.

In a future increment, an elapsed appointment on the selected calendar can prompt one private
check-in, such as “Did you get a new or changed prescription at your GP
appointment?” Let the user say the visit did not happen, report no change,
or defer the question. If they report a prescription change, ask for the
medication, the current instructions, and how many repeats the prescription
allows after the first supply. Ask for collection details and provider review
timing when they are relevant and known. Save unknown fields as unknown.

Use the same Care record and refill calculations as the form. The calendar
supplies the prompt. Medication changes come from the user's answer. Keep
health details out of notification previews, deduplicate by calendar event
and profile, and record the source of tool changes for review.

### Booking tasks and Care appointments

The user approved the [Care tasks and appointments
mockup](mockups/care-tasks-and-appointments.html) on 31 December 2026.

Move **Log care** to the profile header. Put **Tasks and reminders** and
**Appointments** before **Care history**. Keep the history category filter,
suggestion review, preventive-check settings, profile editing and the medication
and condition actions. **Refresh** rechecks suggestions against saved records.
**Set follow-up** stays on history entries, with **Schedule next dose** for
parasite prevention. **Already booked** in suggestion review opens the same
appointment fields. Editors use the app's focused Care dialog, which returns
focus to the originating action when dismissed.

An unbooked follow-up creates a private booking task. Its care due date can be
entered directly or calculated from a previous visit. The private booking
reminder defaults to three weeks before care is due at 9 am in the household
timezone. The form previews that date and allows a different lead time, a
specific date, or no reminder. A reminder in the past moves to the next
available 9 am. **Mark booked** completes the booking task, stops its reminder,
and saves a private Planner appointment. **It’s already booked** goes directly
to the appointment form. Care and Planner display the same appointment.
Recording a completed visit closes the matched Care follow-up and recording
a dose completes the dated dose task.

Reuse Planner's date groups in Care, including the earliest upcoming reminder
for task placement and the notification date in Reminders. Recheck suggestions
on care writes and live refresh. Use explicitly linked or unambiguous evidence,
and keep dismissed suggestions dismissed.

On the first startup with the new model, upgrade existing Care accounts in
place. Keep the completed routine logs and convert a saved provider plan to
one booking, provider-check, or dose task at its saved precision. Reuse a
task already linked to that plan. Preserve the time of any outstanding
notification and cancel the old delivery. Plans with no notification keep
that setting. A date in an old plan was a care due date. Record the actual
booking to add a diary appointment. Strip the old timing fields after a
successful conversion. Restoring a backup from before the upgrade runs the
same conversion at startup.

Linking appointments that were previously created elsewhere in Planner,
writing to external calendars, and separate appointment notifications are
later increments.

### Family overview and care history corrections

The user approved the [family overview](mockups/family-care-overview.html) and
[care history editor](mockups/edit-care-history.html).

Care opens on **All profiles**. The profile picker replaces the roster and
opens an individual history, conditions, medications and **Edit profile**.
**Log care** stays in the header and asks for a profile from the family view.
Keep **Add profile** in the app header. The family task list and appointment
agenda show each person or pet by name. The same date groups and reminder
controls apply. **Mark booked** and **Log dose** are available across the
family. Suggestions remain available under a collapsible heading. The family
overview uses existing private task and appointment records.

Each history row keeps its current follow-up action and adds **Edit**. The
editor supports the service, category and completion date. **Delete entry**
requires confirmation, cancels any open booking or dose task and its
reminders, and retains any booked appointment in the diary. Editing a
completed entry preserves the dates of its linked work. Review schedules
in the existing follow-up and appointment editors.

Bulk history editing and changing the due date of an existing follow-up
from the history editor are later increments.
