# Mobile navigation

The [approved interactive mockup](mockups/mobile-navigation.html) compares
the compact header and bottom bar with the previous stacked menu. The old
menu used 332–376 pixels at 390 pixels wide with sample conversations. The
new header is 56 pixels before the device safe area.

## Where actions move

| Existing action | Mobile location |
| --- | --- |
| Planner, Events, Care and Assistant | One tap from the bottom bar. Assistant opens the full Assistant page. The contextual Assistant button in Events still opens the chat within Events. |
| Settings, Meals, Shopping and Stock & supplies | **More**. The upcoming sections still expose their existing Planner task lists. |
| Switch household and sign out | **More**. Switching opens the existing household picker. The switch appears for accounts with multiple households. |
| Saved conversations and new household or private chats | **Assistant → Conversations**, also available in the contextual Assistant panel in Events. Selecting a saved chat keeps the current page. Starting a new chat opens Assistant. |
| See or change private conversation context | **Private chat** in the mobile header opens the same conversation picker, including from Planner and Events. For a household chat the header shows the active household name. |

At widths of 650 pixels or less, the header and bottom bar replace the sidebar.
Above that breakpoint, the existing sidebar contains the same actions.

The approved preview uses sample page contents and simulated chat and household
choices. This increment connects the new shell to the existing pages and real
actions. Dedicated Meals, Shopping and Stock & supplies workflows remain later
increments. The mockup does not specify new layouts for individual pages.

Chromium checks at 390 and 320 pixels covered the bottom bar, dismissal and
focus in both sheets, saved and new chats, a private chat deep link, switching
households and sign-out. A 1440-pixel check covered the desktop sidebar and
the Events Assistant. Resizing across the breakpoint restored the controls
to the correct location.
