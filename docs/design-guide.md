# Shortlist UI design guide

Use this guide when designing, implementing and reviewing UI changes. A person scanning jobs should be able to tell **what changed, what needs attention and what they can do next** without opening every detail.

Start with [the shared stylesheet](../frontend/src/index.css) for exact values and responsive behaviour. Reuse its semantic HTML styles and classes before adding utilities or new selectors. Look at [App](../frontend/src/App.tsx) for navigation and feedback, [Inbox](../frontend/src/Inbox.tsx) for list interactions and [Sources](../frontend/src/Sources.tsx) for settings. If a shared pattern changes, update this guide in the same change.

## Colour and emphasis

Keep the workspace light. Use dark green for navigation and actions, not as a fill for every section. Use the CSS variables where available; the hex values below are references, not instructions to duplicate styles.

| Purpose | Colour or pairing | Rule |
| --- | --- | --- |
| Workspace / card / inset | `#f6f8f6` / `#ffffff` / `#f8faf8` | Group content with surfaces and `--border` (`#dce4df`), not heavy shadows. |
| Text | `#19322c` / `--muted` (`#5a6d66`) | Keep titles and decisions prominent; mute supporting copy and metadata. |
| Primary action | White on `--green` (`#126148`); hover `#0a4936` | Reserve the solid fill for the main action in a group. |
| Navigation | `#102f29`; current item `#e1fab7` on `#245446` | Use `aria-current` for the active destination. Keep lime for brand and navigation accents. |
| Information / confirmation | `#154735` on `#e3f3e9` | `.info` for local context; `.notice` for a sticky workspace update. |
| Attention | `#7d4215` on `#fff1d8` | `.warning` explains the issue and the next step. |
| Destructive action | `#a32c28` on white | Use `.secondary.danger-text` with an explicit verb, not red alone. |
| Keyboard focus | `#b96a12` | Preserve the 3px `:focus-visible` outline and 4px offset. Never clip it. |

Pair status colour with words. Use `.status-pill` with `.status-ready`, `.status-pending` or `.status-loading` for compact states. Use `.tag` for metadata and `.score` for ranking, not as substitutes for buttons. Check new colour combinations for at least 4.5:1 contrast for normal text and 3:1 for large text and essential control boundaries.

## Typography and copy

- Use **Manrope Variable** at 800 for headings, brand and scores. One `h1` per view (30px, 26px at ≤820px), `h2` for sections (22px), `h3` for subsections (18px). `.title h2` is 21px, dropping to 19px at ≤660px. Choose levels by structure, not size.
- Use **Inter Variable** for the interface: 15px/1.55 base, 14px paragraphs and controls, 13px `small` for secondary details. Reserve `.eyebrow` uppercase for short section labels.
- Use sentence case and concrete verbs. Write “Save criteria” rather than “Submit”. In a job row, lead with the role and employer; put location and dates below. Keep explanations near the decision they affect.

## Layout and spacing

Use `.scenic-header` with a decorative `Trail` scene for a compact section introduction, as in Digest and Sources. Keep controls outside the illustration so focus outlines stay visible. Reserve the larger `.hero` for My Profile.

Choose the container first. Let its `gap` do the work rather than adding margins to every child.

| Relationship | Use | Desktop spacing |
| --- | --- | --- |
| Label to field | `label` | 7px |
| Related actions | `.row`, `.end` (right aligned), `.spread` (opposite edges) | 10px, wrapping |
| Sections or form groups | `.stack` | 20px vertically |
| Paired fields | `.columns` | 20px between rows, 24px between columns |
| Supporting detail inside a section | `.inset` | 18px padding, 12px radius, no shadow |
| Independent task or section | `.card` | 28px vertical / 32px horizontal padding, 17px radius |

### Alignment and justification

| Content | Alignment |
| --- | --- |
| Page and section titles, descriptions, form labels and inputs | Left. Keep related text on the same starting edge. |
| Section header with actions | `.spread` with the heading first and a trailing button or `.end` group. Keep the actions right-aligned even when they wrap. |
| Filters, search and inline tools | Left in `.row`, in reading order. |
| Form footers and confirmations | Right in `.end`, even for one button. Secondary actions first, primary last in DOM order. |
| Scores and numeric table columns | Right, with tabular numerals. Align the column heading to match. |
| Status and metadata | Beside their subject or in a consistent trailing group. |
| Standalone empty results | Centre with `.empty-state`. Keep inline help and errors left-aligned. |

Use `.workspace` (1100px maximum) rather than a second page-width wrapper. Avoid cards within cards. Use `details` and a descriptive `summary` for optional diagnostics.

- **≤1040px:** the sidebar narrows; let controls wrap. Nested columns collapse at 900px.
- **≤820px:** navigation moves to the bottom. Preserve the workspace’s 115px bottom clearance. Stacks use 16px gaps and cards use 20px padding.
- **≤660px:** columns stack, cards use 18px padding and text inputs use 16px type. Keep actions reachable without horizontal scrolling. At ≤385px cards use 15px padding. Settings uses a two-column switcher on phones so labels wrap at word boundaries. Digest totals stay in a single row and usage metrics in two columns.
- Keep job results close to the search field. Put advanced options in **Filters & sorting** and show applied filters as removable buttons even when the panel is closed. Return focus to the filter button on Escape or **Show results**.
- Test long job titles, employer names and URLs. Let content wrap before hiding information or shrinking text. Keep DOM order meaningful when columns stack.

## Navigation and drafts

Use workspace links with native hrefs and preserve Back/Forward. The path selects the screen (e.g. `/digest`, `/shortlist`, `/shortlist/<id>/tailor`, `/experience/skills`, `/settings/schedules`, `/usage`). Discovery filters and offsets use the URL fragment to avoid sending searches in app-shell requests. They are still visible in browser history. Never put draft contents, credentials or notes in URLs or persistent browser storage.

Keep edited forms mounted when moving between panels. Pause background polling in hidden panels and warn before leaving the document with an unsaved draft. Keep failed submissions editable. Reserve workspace-wide blocking for session and connection changes; show progress and errors in the responsible section.

## Interaction and discoverability

A control must look actionable **before** hover or focus. On a touch screen, can you tell what opens, expands or changes without tapping first? Never depend on colour, cursor or hover alone.

| Intent | Persistent cue |
| --- | --- |
| Destination | Underlined link, or a trailing `ArrowRight` for a navigable card. Keep the arrow on mobile. |
| Disclosure | Native `details` and `summary` with a down chevron that rotates when open. The stylesheet supplies one if the summary has no SVG. Don't add a second marker. |
| Additional disclosure trigger | Button with chevron, `aria-controls` and `aria-expanded` synchronised with the same content, as in Inbox. |
| Standalone action | Outlined `.secondary` button, e.g. Clear filters. Reserve underlined `.ghost` text for low-emphasis actions in a clear control group. |
| Selectable option | Outline or segmented control, with a distinct selected surface and an accessible selected state. |
| Static content | Plain labels, neutral `.tag` metadata, compact `.status-pill` states and unboxed `.score` numbers. No arrows, underlines or hover effects. |

### Interaction states

- **Default:** show the persistent cue. **Hover:** reinforce it with a surface, border or underline. **Keyboard focus:** preserve the shared outline. **Active:** show immediate press feedback.
- **Selected or expanded:** keep the selection or chevron visible after the pointer leaves. Match the visual state to native semantics, `aria-pressed`, `aria-current` or `aria-expanded` as appropriate.
- **Disabled or loading:** prevent repeat actions, preserve the control's position and explain why it's unavailable. Show progress in words as described below.

## Buttons, icons and forms

| Intent | Markup | Example |
| --- | --- | --- |
| Main next step | Plain `button` | Save criteria |
| Alternative | `className="secondary"` | Preview changes |
| Low emphasis | `className="ghost"` | Cancel |
| Destructive | `className="secondary danger-text"` | Clear discovered jobs |

Use one primary action per decision. Default buttons have a 44px minimum height, 10px × 18px padding, 10px radius and 14px/620 text. Secondary buttons use a white fill and `#cbd9d2` border; ghost buttons are transparent with 8px padding. Both hover to `#edf5ef`. Keep the shared 150ms background transition and disabled opacity (0.55).

- Use links for destinations and buttons for actions. Set `type="button"` for non-submit actions in forms. Put secondary actions before the primary in `.end`. Explain irreversible consequences before confirmation.
- Use `lucide-react` outline icons with inherited colour and consistent meanings. Default to 16px beside labels and 20–22px in section titles. Reuse [ProviderLogo](../frontend/src/ProviderLogo.tsx) for provider marks. Don’t use emoji as controls.
- Prefer icon plus text for unfamiliar or consequential actions. Hide decorative icons with `aria-hidden="true"`. For a familiar icon-only action, give the **button** a contextual accessible name, e.g. `aria-label="Save Product Designer at Acme"`. Use `aria-pressed` for a toggle with a stable name. Aim for a 44×44px touch target; `.icon-btn` is a compact 38px minimum, not the default for mobile.
- Give every field a persistent label. Use `fieldset` and `legend` for related choices and `.check` for checkbox rows. Keep the shared `#82928a` border, `#66756d` placeholder, 44px minimum height, 9px corners and 10px × 12px padding for text controls. A placeholder is an example, not a label.
- Keep entered values after errors. Connect help and errors with `aria-describedby`, mark invalid fields with `aria-invalid` and explain how to correct them. Don’t leave a disabled action unexplained.

## Loading, empty and error states

Shortlist already uses `role="status"` messages. [Inbox](../frontend/src/Inbox.tsx) uses static placeholders on first load. Skeletons and custom tooltips are not shared components. Use them only when they improve the interaction.

| Situation | What to show |
| --- | --- |
| First load, simple content | A short status such as “Loading sources…” in the content area. Keep navigation available. |
| First load, predictable list or cards | Show a few skeleton rows matching the final layout, plus one accessible loading status. |
| Refresh or filter change | Keep useful results visible, indicate “Updating postings…” and make clear when results are stale. Don’t flash back to skeletons. |
| Save or other mutation | Change the label to “Saving…”, prevent duplicate submissions and disable only affected controls. Restore them on success or failure. |
| Long discovery run | Show the current stage. Use labelled `progress` when progress is measurable; omit its value when indeterminate. Never invent a percentage. |
| Successful but empty | Distinguish first use (“Follow a source to get started”) from no matches (“No jobs match these filters” + “Clear filters”). |
| Failure | Replace loading indicators with a specific explanation and recovery action. Never report a failed fetch as zero results. Reserve `role="alert"` for urgent errors. |

**Skeleton recipe:** For Inbox, reserve the job row’s padding, title line, shorter employer line and score space. Use rounded `#e8eeeb` blocks on the normal surface. Make placeholders static by default, `aria-hidden="true"` and non-interactive. Set `aria-busy` on the updating region and keep the single `role="status"` message outside it so announcements aren’t deferred. Clear busy state on every exit. Respect `prefers-reduced-motion` if adding animation.

## Tooltips and help

1. **Essential to completing the task?** Put it inline. Costs, privacy implications, validation errors and reasons an action is unavailable must work without hover.
2. **Longer explanation or links?** Use `details` or a labelled disclosure button with `aria-expanded`. Touch users must be able to open and close it.
3. **Short, optional hint?** A tooltip may explain an unfamiliar term or icon. Write one short phrase, e.g. “Undo dismissal”. Don’t repeat a visible label or rely on the native `title` attribute.

For a custom tooltip, use a compact dark navigation-colour surface, white 13px text, 8px radius and an 8px gap from the trigger. Wrap text and flip placement near viewport edges. Show on keyboard focus and after a brief pointer hover. Keep it open while hovered or focused, dismiss on Escape or when both leave, and leave focus on the trigger. Connect `role="tooltip"` via `aria-describedby`; the trigger still needs its own accessible name. Never put controls inside a tooltip or attach it solely to a disabled button.

## Before merging a UI change

- [ ] Without hovering, distinguish controls from labels, scores and status pills. Verify wrapped action groups stay aligned and disclosure indicators match their content.
- [ ] Compare with a neighbouring screen. Reuse existing classes, icon meanings and action hierarchy.
- [ ] Check desktop, 820px, 660px and a narrow phone (320–385px), plus 200% zoom. Verify the last action clears bottom navigation.
- [ ] Use only the keyboard, then touch. Check focus visibility, accessible names, Escape handling and focus return after dialogs close.
- [ ] Exercise slow loading, refresh, empty, failure, retry and success where applicable. Check reduced motion and status announcements.
- [ ] Cover changed interactions in the relevant `*.test.tsx` file. Run `npm test` and `npm run build` from `frontend/`.
