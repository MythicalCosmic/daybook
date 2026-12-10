# Changelog

## 0.10.0 — 2026-12-10

### Ko‘z: the pharmacy's cameras become a sensor
- **A Ko‘z box** on a Windows computer at the pharmacy (`DaybookKoz-Setup-0.3.0.exe`) reads the
  NVR's cameras and finds people on the computer itself. Daybook receives counts, alerts and
  still pictures; video leaves the pharmacy only while someone watches it.
- **Visitors and receipts, hour by hour**: who came in, who bought, who left without buying, the
  longest wait and who stood at the counter.
- **Alerts in Telegram** with a picture: a queue that keeps growing, nobody at the counter; the
  first to tap "Men boraman" takes it.
- **Live**: every camera on one wall, one camera large with live video through Daybook's relay
  (smooth from anywhere), a TV mode; staff told apart from customers by the colours of their
  uniform (Sozlamalar › Xodimlar formasi); heads blurred where privacy asks.
- **Video receipts**: beside a receipt, the till's video at that moment.
- Ko‘z starts switched off: an owner turns it on in Sozlamalar › Modullar, then pairs a box under
  Ko‘z › Kameralar va qutilar. Managers get its permissions. Its camera page is called
  "Jonli efir" so it isn't mixed up with the new Jonli board.

## 0.9.0 — 2026-12-10

### Jonli: every pharmacy, live, on one screen
- **A new page, Jonli** (right under the overview, with a red dot): every branch as a room with the
  people in it now. Pharmacists wear a green ring and the pharmacy sign; a late arrival an amber
  ring and how late; someone due within two hours is a dashed seat, and the absent are faded,
  marked "Kelmadi" or "Sababli". Each room says whether it is open and whether a qualified
  pharmacist is on duty, and shows its tasks (done, open, overdue), its fridge and room readings
  and its sales through the day.
- **The day's numbers on top**: at work (with a curve of the day), late, tasks done of all,
  overdue, storage conditions, today's sales.
- **What happens, as it happens**: arrivals (Face ID, the app or the bot), departures, finished
  and overdue tasks, readings and each branch's first sale, newest first. A Face ID check-in shows
  within seconds.
- **Kun filmi, the day as a film**: drag the timeline to any moment of the day, or press play and
  watch the whole day in 30 seconds, a minute or two. Yesterday is one click away, and any of the
  last 400 days can be replayed. Space plays and pauses, the arrows step five minutes.
- **TV mode** for a screen on the office wall: full screen, dark, large type.
- On a phone too, in Uzbek, Russian and English. A branch head sees only their branches, and a
  section the viewer may not open (tasks, sales) is simply not drawn.

### Face ID: each terminal counts its own people
- **A number belongs to its terminal.** Every Hikvision terminal numbers its people on its own,
  but a link from a number to a person used to hold for the whole company: number 4 at one
  pharmacy could be someone else's number 4 at another, and their scans counted for the wrong
  person. A link can now hold on one terminal ("Only on this terminal", the default when the
  terminal is known) or on every terminal; links made automatically from a name belong to the
  terminal whose scan matched it. Existing links keep working as before.
- **The name check** (Face ID › Settings, on by default): when the company's link for a number
  points at someone whose name clearly isn't the one the terminal sends, the scan isn't counted
  for them; it waits as a number to link on that terminal ("Another name on this terminal").
  Cyrillic and Latin spellings, short first names and a surname alone all count as the same.
- **Linking a number now turns its earlier scans into attendance**: the scans of the last 7 days
  (a setting, 0 to 30) that waited for a person become check-ins and check-outs exactly as if the
  link had been there, without sending anyone a message; the toast says how many. Scans from
  before the terminal was added or delivered over a day late are never counted.

### Faster
- **The dashboard's pulse** (every open dashboard asks every 15 seconds): an idle poll is 2 database
  queries instead of 63; badges refresh right after any change. Time off requests from the mini
  app and Telegram now refresh the dashboard's time off page too.
- **Pages that read row by row now read at once**: stock movements (503 queries → 3, 380 → 57 ms),
  a stock count (100 → 5), goods receipts, the defektura, equipment custody, planning and
  depreciation, pay setups, pharmacist coverage, the knowledge base, the leaderboard and the AI
  agents. All 422 pages together ask the database a quarter less.
- **The owner's money page and the cockpit** read each setting once and sum the months in the
  database: the money page asks 63 times instead of 96 and answers in half the time.
- **The mini app's first screen** is one script and one stylesheet instead of 29 files: a faster
  first open on a phone's mobile data. The employee's task list asks 14 times instead of 61.

### Fixed
- **New companies that sell medicines start on VAT** (12 %): medicine sellers can't use the
  turnover tax (Tax Code art. 461 p.2). Saved settings are unchanged, the warning stays, and the
  owner still confirms the regime.
- **Prescriptions**: a narcotic or psychotropic prescription's validity is counted in the
  company's own days, not by the UTC clock (one dispensed just after midnight on the day after it
  expired wasn't flagged).
- **Join requests**: a former employee's "left on" day is the company's day, not the UTC one.
- **Logs** never print a Face ID terminal's secret address or Telegram's launch data in full.
- **Checks are green again**: lint, and six tests that depended on the day they ran (the hiring
  list, time off "this year", a leaving date in the mini app, the morning bill reminder, turning
  an insight into a task, the contracts demo in December) now read fixed days.

## 0.8.4 — 2026-12-08

### Unchangeable lists: grades
- **A grade on every line**, 1 to 5, with half points (4.5). The grid shows each grade in colour
  (5 green, 4 light green, 3 amber, below that red) with the day under it, and every student and
  topic shows its average. Lines written before grades that kept the grade in their note
  ("4.5 ball") show it as their grade; nothing written is touched.
- **Grade a whole topic at once** (Baholash): pick the topic and the day, tap each student's grade
  or "everyone 5" and fix the few, write them all in one go. Students who already have a line are
  skipped. Built for a phone: big buttons, a bottom sheet.
- **Change a grade** in one step, with the reason: the old line is struck through and the new grade
  is a new line, so the journal still shows what it was.
- **Results** tab: the list's average, how much is graded and studied, the top students, how the
  grades spread, students ranked by average with the topics each still lacks, and each topic's
  average (which one to go over again). A student's name opens their card: every topic with its
  grade.
- **On a phone** the grid becomes one card per topic; the first unfinished topic is open, the
  others fold to a row of small grade squares.
- **Copy for the next session**: a new list with the same students, teacher and branch (and the
  topics, if asked), named with today's date.
- **Download for Excel**: the grid with grades and averages. The print and the journal show
  grades too, and the lists page shows each list's average.

## 0.8.3 — 2026-11-21

### Unchangeable lists (O‘zgarmas ro‘yxat)
- **A study register kept like a bound journal** (O‘qitish › O‘zgarmas ro‘yxatlar): numbered
  topics down the side, students across (staff from Daybook, or typed-in names such as interns
  from a college), and who studied which topic on which day, written by whom.
- **Nothing written is ever changed or deleted.** A mistake is taken back by a correction: a new,
  visible line with its reason; the old line stays in the journal, struck through, and the cell can
  be marked again. Topics and students lock once a line mentions them.
- **Seal** a finished list: nothing can be added afterwards, and the list shows who sealed it, when,
  and the seal's fingerprint.
- **Quiet edits show**: every line carries a fingerprint chained to the line before it, so a line
  changed outside Daybook breaks the chain and the list says so.
- The **Journal** tab lists every line in order; **Print** gives a clean page for an inspector
  (save it as PDF from the print dialog).
- Reading needs training view, writing training manage; a branch's list is seen by that branch's
  people.

## 0.8.2 — 2026-11-12

### Reports for banks and investors
- **Balans**: the balance sheet as of any day (cash and bank, what you're owed, stock at cost,
  equipment at book value; suppliers, loans due within a year and later, taxes, staff, dividends;
  the owner's money and retained earnings), every line explained, gaps in the books named.
- **Hisobot tayyorlash** (Finance › Hisobotlar, Egasi paneli): a clean PDF for a bank, a partner or
  a buyer, in Uzbek, Russian or English: a summary page, profit and loss (with last year's period),
  cash flow, the balance sheet and notes; built in the background, downloads by itself, or comes
  to your Telegram.
- **What the business is worth**: a range from two methods with their formulas (profit before
  depreciation, interest and equipment × a multiple you can change; assets less debts).

### Loans, taxes and contracts
- **Loans**: the bank's terms (annuity, equal principal, interest-free, grace months, or the bank's
  own schedule), each payment split into principal and interest (only interest is a cost), early
  repayment, a reminder before each payment with "Paid from…" in Telegram, late payments on Egasi
  paneli, and every instalment in the cash forecast on its own day.
- **Supplier payment terms**: 30 days after delivery, or a day of the next month; bills and goods
  received on credit take their due date from them; "Overdue to suppliers".
- **Tax calendar** for your regime (VAT, simplified VAT, profit tax, personal income tax, social
  tax, property and land tax): each deadline with an estimate from the books and its formula, a
  reminder before it, "paid" linked to the payment; every rule cites its article of the Tax Code.
  Turnover tax against VAT on your last 12 months. Always: check with your accountant.
- **Contracts**: leases and supplier and service contracts with their scans, a reminder before each
  ends or before its notice deadline (keep renewing / give notice, also in Telegram), rent in the
  cash forecast, a warning on Egasi paneli for a lease ending soon.

### Truer numbers and a quieter buddy
- The cash forecast counts payroll that isn't booked yet ("Payroll (estimate)"), so the cockpit's
  runway and low point, cash alerts, the weekly advisor and What-if no longer show more cash than
  there is; "safe to take" never counts the same salary twice.
- The AI buddy never stands over buttons, fields or bars, and hides while a dialog is open.
- The demo reads Uzbek everywhere from the start; its new pharmacy's fit-out is an investment and
  its rent deposit is owed back.

## 0.8.1 — 2026-11-12

### Davomat inside Telegram
- Davomat's bot has a real Mini App: the **Davomat** button next to the message field opens the
  web app inside Telegram, signed in through Telegram (no password). "Open Davomat" buttons open
  it the same way. People without the web app keep the command menu.
- **Link my Telegram** for every web user (Settings › Your account), a reminder on Settings ›
  Telegram until you have, and in the setup wizard's last step: the admin then gets the "who
  came" message with the photo for everyone who scans, their own scans included. In Davomat a
  separate Face ID bot token no longer takes those messages to another bot.
- The session-ended page shows the organization's own name and brand.

### Sessions inside Telegram keep themselves alive
- The dashboard opened from a bot (Daybook's owner bot, Davomat's bot) no longer says "Session
  ended" after an hour: a Telegram sign-in is a real session with its own rotating key, listed
  under your devices ("Telegram · iOS") and ended by "log out everywhere". Being offline is now
  "No connection" with Try again, not "Session ended".
- The same for Daybook's employee mini app after a day.

### Loading that never lies
- A page never says "nothing here yet" while its data is still on the way: the loading skeleton is
  in place from the first moment (it fades in after 150 ms, so quick answers never flash it).
- A slim loading bar across the top while a page or data you're waiting for loads; live refreshes
  of what's already on screen never show it.
- Face ID's live feed: the first scans show even with the mouse over the list, and changing the
  day or filter keeps the last list (dimmed) until the new one arrives, instead of a moment of
  "no scans".

## 0.8.0 — 2026-11-11

### Egasi paneli: the owner's page for the morning
- A new first page for owners, and where they land after signing in. Profit this month by
  pharmacy (revenue, gross margin, costs, profit and margin against last month), ranked, with a
  trend line and a green, amber or red state. Costs not tied to a pharmacy show apart.
- Cash now, how many days it lasts, and the next 90 days as a line with the low point marked,
  next to the payments that cause it ("23 Nov: 109.7 mln, 40 mln under your buffer").
- **Waiting for your decision**: join requests, expense claims, time off, overtime, advances,
  bonuses and fines, write-offs, requests to leave and job changes, each with its own one-tap
  buttons, here or in Telegram.
- **What the numbers say**: checks run at 07:00, 13:00 and 19:00 (company time): cash falling
  under your buffer within 30 days, a pharmacy's margin or profit falling, an expense jumping
  above its 8-week average, overdue debts piling up (owed to you or by you), stock growing while
  sales fall, staff costs taking a bigger share. Each says why, with the numbers, and what to do:
  acknowledge, dismiss or make it a task. Urgent ones also go to the owner bot, outside quiet
  hours.
- A manager sees only their pharmacies; nobody without access to finance sees money.

### Maslahatchi: the business advisor
- Every Monday at 08:00, a weekly review in the owner bot and on AI › Maslahatchi: what went
  well, what went wrong and three suggestions, each tied to the week's numbers. Claude writes it
  only from those numbers and every figure is checked; without AI it is written from templates.
  A monthly review comes on the 1st.
- **Maslahatchidan so‘rang**: a chat that knows the numbers you may see (finance, sales, stock,
  people) and can try "what if" on the cash forecast, such as a new pharmacy's rent from January.
- A new chibi in the agents' room, in a navy suit with a briefcase.

### Mening pulim: the owner's money
- **Safe to take**: business cash minus everything due in the next 30 days (bills, taxes,
  distributors, loan instalments, payroll), minus your buffer (a month of fixed costs unless you
  set it) and planned purchases, never below zero, with every reason listed. This month's draws,
  six months of profit against draws, and a monthly amount the forecast can carry.
- Take money out or put it in from the page; above the safe amount it asks you to confirm.
- **Partners and dividends**: shares that always add up to 100%, a dividend round suggested from
  the period's profit and split by shares, each part paid as an owner draw, and a profit-share
  report per partner.
- The buffer is one setting: the cockpit's cash warning uses the same amount.

### Org chart (People movement › Org chart)
- The whole company as one tree: the owner on top, departments (or pharmacies, with a switch
  between the two) with their heads and headcount, people under their manager by job title, and
  open vacancies as dashed places that open their hiring board.
- Search a person, fold parts, zoom, hover for their card, click for their page; print it or
  save it as a PDF. On a phone it is an indented list.
- Drag a person onto another department, pharmacy or manager (or use the keyboard, or
  "Move…") and the job change dialog opens filled in: the move is a proposal that needs the
  usual approval and applies on its day.

### Equipment (People movement › Equipment)
- Who holds what: lab coats, badges, keys, the cash-box key, phones and scanners, with what is
  confirmed, what someone took when they left and who is leaving soon with things to return.
- **Give**: several things at once, with a photo; the employee gets one message and confirms in
  the app ("I have it"). **Take back**: the condition, a photo and a note; a damaged or lost item
  can be written off and, if you choose, a deduction proposed to payroll.
- "10 lab coats" becomes ten numbered items with their size. Leaving lists the person's items
  with Came back, Lost or Deduct, and Person 360 has an Equipment tab.

### Reviews (People movement › Reviews)
- Open a review round for everyone or chosen positions or pharmacies, with a ready set of
  questions for a pharmacy (dispensing and storage rules, customer care, cash discipline,
  teamwork, learning) or your own, and deadlines for the self part and the reviewers' part.
- Each person answers in the app, one question at a time, with a reminder the day before the
  deadline. Their reviewer (their department head, else their pharmacy's manager, else the owner)
  sees the answers next to the person's numbers for the period, kept as they were, and gives a
  rating, a short summary and an outcome.
- Outcomes follow through as proposals: a raise or a promotion becomes a job change, a bonus a
  payroll proposal, an improvement plan one to three goals with dates. Nothing changes pay
  without the usual approval. The person reads the published review in the app; the round shows
  the ratings, the outcomes and what the raises and bonuses cost.
- With AI on, **Draft with AI** suggests the reviewer's summary from the answers and the numbers,
  as text to edit; it never rates or decides.

### Ustoz: the tutor writes questions for your approval
- The chat on Learning › Ustoz is a fixed window: the page never grows, messages scroll inside,
  the box to write in stays at the bottom, and a "new messages" button shows when you have
  scrolled up. On a wide screen the findings and the chat sit side by side.
- Ask the tutor for questions ("5 questions on the cold chain from this page") and it writes them
  in front of you, of all seven kinds, as cards that look as learners will see them, the right
  answer marked. Each is a draft until a person presses **Tasdiqlash** (or edits or deletes it);
  a quiz card publishes its questions and the quiz in one tap. The tutor never publishes.

### Maqsadlar: business goals
- Goals measured from the company's own numbers, never typed by hand: revenue, gross and net
  profit, margin, pharmacies open, headcount, staff turnover, average check, late arrivals and
  training completion. Each shows its progress, a forecast to the end of its period and whether
  it is on track, at risk or off track; the owner bot says when a goal turns at risk.

## 0.7.0 — 2026-11-10

### Hiring (HR › Hiring)
- Post a vacancy (position, branch, pay, up to eight questions, a diploma photo if you need one)
  and share its bot link or QR code: download the QR, print an A4 poster, or send the link in
  Telegram. Applicants open it in the employee bot, answer the questions one by one, share their
  contact and, when asked, a photo of their diploma or certificate.
- Each vacancy has its board: New, Screening, Interview, Offer, Hired, and Turned down on demand.
  Move people by dragging, with the keyboard or with the arrow on a card. An interview, an offer
  or a refusal can tell the applicant in Telegram, in their language.
- **Hire** in one tap: the applicant joins with the vacancy's position, branch and role and goes
  through the usual account setup. When you can't hire someone (a role you may not give, for one)
  the page says why.
- New applicants show as a badge on Hiring, and whoever hires for that branch hears about them in
  the inbox and in Telegram.

### Policies (HR › Policies)
- Publish the company's rules (dispensing, storage and temperature, cash discipline…) with the
  positions and branches they apply to and the days people have to sign. Everyone they apply to
  reads them in the app and signs with **O‘qidim va roziman** (I have read and agree).
- A new version asks everyone again; a small edit (a typo) keeps the signatures. Any two versions
  can be compared word by word.
- Each policy shows who signed and when, who is waiting and who is late, with **Remind**. A
  reminder goes the day before the deadline, and a late person's manager hears about it the day
  after. New staff are asked as soon as they join.
- Person 360 › HR shows where each person stands. In the app, Rules is under Me, and Home shows
  what is left to sign.

### Leaving (People movement › Leaving)
- An employee asks to leave in the app, with the last day they wish for and, if they like, why.
  The request reaches HR in the inbox and in Telegram with Agree and Decline; HR can also start a
  leaving themselves.
- Agreeing makes a handover list: the equipment the person holds, their open tasks, keys and
  documents. Items handed back in Assets and tasks finished tick themselves.
- On the last day's evening the person's access ends by itself, payroll's final settlement
  prepares the final payslip, and the handover list is kept as it was. The person can withdraw
  until the day before; HR can call it off with a reason. Exit answers and "would hire again" stay
  private to HR.

### Job changes (People movement › Job changes)
- Propose a new position, home branch, department or pay from a day. Once approved, it applies by
  itself on that day through the usual services (the role follows the position, pay goes through
  payroll's pay change) and shows in the person's Career timeline on Person 360 and in **My
  history** in the app.
- Approving takes the matching permissions (people for position, branch and department, payroll
  for pay). Nobody approves a change to their own job, and only an owner changes an owner's.

### Also
- Ask AI can tell who is leaving and when, and which job changes are coming: names and dates only,
  never reasons or pay.
- The status page's Uzbek text uses the proper ‘ marks.

## 0.6.2 — 2026-11-10

### Face ID: its own Telegram bot
- **Face ID › Settings › Telegram bot**: paste a bot's token (from @BotFather) and everything Face
  ID sends goes through it: scans with their photo, unknown faces, numbers not linked yet, each
  person's own check-in message and the arrival posts in groups (where the bot was added; elsewhere
  the employee bot still posts them). The token is checked with Telegram, kept encrypted and never
  shown again; a test message, a new token or removing the bot are one click.
- Telegram lets a bot write only to people who pressed **Start** in it: the card shows who still
  has to, with a link and a QR code to share. The bot welcomes them in their language.
- Without a Face ID bot nothing changes: the usual bots send these messages.

### Ask AI: delete a conversation
- A bin on each conversation in the list (and in the phone's history), and **Delete** at the top of
  an open conversation, after a confirm. The conversation and its messages are gone for good.

### Status page and alerts
- `deploy/status`: a monitor on a second server checks Daybook and Davomat every minute (health,
  the dashboard, the terminals' address, certificates), shows a public status page with 90 days
  of uptime and incidents, and tells a Telegram chat when something goes down and when it's back.

## 0.6.1 — 2026-11-10

### Face ID: today's scans first when a terminal is connected
- A terminal connected for the first time uploads every scan it ever stored, oldest first: often
  hours of old scans before today's. They are still skipped, and now **a small helper brings
  today's scans in right away**. Run it on a computer in the terminal's network and new scans show
  within seconds. It stops by itself once the terminal has caught up.
- **Get today's scans now** on the terminal's card (and in the setup wizard) while old history is
  coming in: download the helper with this terminal's address filled in, and copy the command to
  run (Python 3.9 or newer, nothing to install; it asks for the terminal's password and never keeps
  it). The helper is also `deploy/faceid/catchup.py`.
- The terminal's address on the server now also says how far its old history has come.

### Face ID: "Came" without guessing "Left"
- With one terminal at one door, a scan doesn't say whether someone is coming or going, and most
  people scan only when they come. **Face ID › Settings › How people use the terminal**:
  - **Only when they come** (now the default, existing companies included): the day's first scan
    is "Came", a later one is only "Seen" (kept with its photo), never "Left". The day closes by
    itself at the shift's end, with no "you forgot to check out" messages. Lateness stays exact;
    leaving time, early leave and overtime aren't recorded in this mode.
  - **When they come and when they leave**: the first scan is "Came", the next "Left", as before.
- **A new day is never a departure** in either mode: a check-in still open from yesterday no
  longer turns this morning's scan into "Left" (someone in at 16:43 who scanned the next morning
  was shown as leaving after 16 hours). A night shift's morning scan still checks out.
- Entrance and exit terminals work as before. Davomat's example organization now scans only on
  arrival too (`davomat_demo --scan-mode both` shows departures).

### Davomat
- **A new mark**: a bold D with a check cut into it, on an indigo tile. It is in the tab, the sidebar,
  the sign-in page and the first paint. The files, and a picture for the organization's Telegram
  bot, are in `deploy/davomat/brand`.
- **The sign-in page** on a desktop: the organization, the headline and the live board on a dark
  indigo panel, and the form on its own beside it. One indigo family and the status colors, in
  light and dark; a phone gets the form under the organization's name. The setup page's light is
  calmer too.

### Fixes
- A deploy no longer stops when migrations take more than two minutes: the backend now has five
  before its health check counts. On 0.6.0 that kept the site down for five minutes.

## 0.6.0 — 2026-11-10

### New: training (People › Training)
A module an owner switches on per company (Settings › Modules: **Training and quizzes**). Until then
nothing changes.
- **Video lessons**: upload a video (up to 2 GB and 3 hours, in pieces that pick up again after a
  dropped connection) and Daybook makes it a phone-sized 720p video with a poster, or paste a YouTube
  link. Notes under the video, topics, and who the lesson is for. An uploaded video's speech can be
  written down as text, for search and for writing questions (when the speech service is set up).
- **Who watched what**: only seconds really played count, skipping ahead never does, and a lesson is
  watched at 90 %. For each lesson: who never opened it, who is watching (how far, which parts), who
  watched it and when; for each person, every lesson.
- **Courses** of lessons, knowledge base pages and quizzes, step by step or in any order; optional or
  mandatory; for everyone or chosen positions and branches; a deadline and a renewal every N months;
  a PDF certificate with its own number.
- **Mandatory training**: everyone a mandatory course is for gets it, new people too. Reminders
  before the deadline, notices when late, and the manager is told after N days late. Managers assign
  courses, move deadlines, exempt or cancel.
- **People**: the people × mandatory courses grid, each person's training page, and an overview with
  completion, who is late and the minutes watched; Today gets a training tile.
- **Knowledge base**: pages get topics, and the Readers list shows who opened a page, how long they
  read, how far down and which version (also without the training module).

### New: quizzes, the question of the day, regular checks (People › Quizzes)
- **Question bank** with seven kinds of question: one answer, several answers, true or false, put in
  order, match pairs, type the answer, a number with its unit; pictures, topics and difficulty.
  "Write questions from…" a page or a lesson drafts them for you to check and put into use.
- **Quizzes**: a fixed list or a fresh random draw from topics for each person, shuffled answers, a
  time limit, a pass mark, attempts and a wait between them, partial credit, and the right answers
  shown after, once passed, or never. Results: every attempt, the score spread, the hardest
  questions; a manager can let someone start again.
- **The question of the day**: on workdays each person gets one question, from their weakest topic
  first, in the bot (one tap for one-answer and true-or-false questions) and on the app's Home.
- **Regular checks**: a quiz sent to chosen people every week or month with a deadline, reminders at
  half time and two hours before the end, and the results to managers (who passed, the weakest
  questions, who didn't answer).
- **Skill matrix**: people × topics, each scored from their recent answers (weak, OK, strong).

### New: the tutor (Ustoz)
- A new agent in the agents' room, with its own chibi (a mortarboard, round glasses and a pile of
  books). Every week it sends managers the training report: mandatory training done and late, the
  week's tests, the weakest topic, the top learners, and who needs help.
- **Suggestions** to accept in one tap: assign a course to someone weak in a topic, add a lesson
  that is missing, a strong colleague who could coach, thank the week's best learners.
- The day after a weak test, a person gets a short note with the lesson that helps.
- **Ask the tutor**: a chat about your people's training, on the tutor's page.
- The tutor runs while the AI module is on, without Claude too (templates and rules); with Claude,
  Haiku words the report and writes the questions. Courses, quizzes, the question of the day,
  checks and the skill matrix work with the AI module off.

### New: recognition (People › Recognition)
A module an owner switches on per company (Settings › Modules: **Recognition**).
- **Points** for lessons watched, quizzes passed, courses finished, the question of the day, checks,
  learning streaks, thanks received and shared work done on time; each company sets its own numbers
  (Settings › Recognition). Points are never money.
- **Ten levels** (Yangi boshlovchi to Afsona), **15 badges** (first lesson, perfect score, a 7, 30
  or 100 day streak, topic expert, early bird, helper and more) and **learning streaks** that days
  off and leave never break.
- **Thanks**: thank a colleague with a badge and a note (the app's "Say thanks", the bot's /kudos,
  or a person's page in the dashboard); they get points and a message with "Say thanks back".
  Owners can hide one; thanks can also be posted to the branch's linked group.
- **Leaderboards**: this week, this month and all time, for the company or a branch, with a podium;
  staff see the top ten and their own place (a setting); export to Excel.

### New in the mini app
- **Kurslarim** (My training) on Me, and Home cards: the open mandatory courses, the question of the
  day answered in place, an open check with Start.
- **Courses and lessons**: the video resumes where you stopped and counts what you watched, even
  with a weak connection (reports go out later); "Next step"; certificates as PDF.
- **Quizzes**: one question a screen with big buttons for every kind, answers saved as you go, a
  timer, then the score and the review.
- **Achievements**: your level, this week's points and your streak on Home; badges, points history
  and the leaderboard; confetti and a buzz for a passed quiz, a finished course, a new level or
  badge, the day's question right and a task done on time.

### New: Davomat, Face ID attendance as an app of its own (docs/DAVOMAT.md, docs/davomat/)
The same code run as its own edition (`EDITION=davomat`) on its own server: one organization with
its locations, only Face ID, attendance and the team. Daybook itself doesn't change.
- **Sign in with a username and password** (locked for 15 minutes after five wrong ones), a
  first-run setup page (the organization and its owner, with the installer's setup code), and
  four roles: Owner, Administrator, Manager (only their locations) and Viewer.
- **Overview**: who is in the building, late (with the minutes), not in yet, on leave, and the
  terminals; the live feed of scans with their photos; who is here now, by location.
- **Team**: employees with photo, position, department, location and Face ID numbers; added by
  hand, imported from Excel or CSV (with a check before anything is saved), or made by the
  terminal itself from a face it knows that nobody added. Each person's day on a timeline, their
  month on a calendar, and their scans.
- **Reports**: by person, department and location (days, hours, lateness, early leaving,
  absences, overtime), the day-by-day chart, who comes on time, compared with the period before;
  Excel and PDF.
- **Its own Telegram bot** (the token pasted in Settings, checked at once): arrivals with the
  photo, lateness and the day's summary; `/today` for managers, `/me` for employees, `/report`
  as Excel or PDF. People link their Telegram by a one-time link or QR code.
- **Install**: `deploy/davomat/install.sh` on a fresh Ubuntu server (HTTPS by itself, nightly
  backups, update, restore and status scripts), and the guides in Uzbek, Russian and English.

### Fixes
- Caddy: a terminal set to HTTPS on the server's bare IP address reached no site and got an empty
  answer, so its scans were lost; they now reach Daybook.
- The timesheet's, the T-13's and the temperature log's column names are translated (they were
  always English).

### For the server
- A new `media-worker` service makes the lesson videos with ffmpeg (one at a time, on at most two
  CPUs), and a new `learning_media` volume keeps them. Caddy sends a video's bytes once Django has
  checked its link, so seeking works and a big video never holds up the site. The nightly backup
  leaves the videos out; a weekly copy keeps the last two (docs/DEPLOY.md).

## 0.5.2 — 2026-11-09

### New: the Face ID page (People › Face ID)
- **Live feed**: every scan with its snapshot, as it happens: who, which terminal, when, and what
  it did (came in on time or late, left with the day's hours, a repeat, not in Daybook, an unknown
  face); today's numbers on top (scans, people in, not in Daybook, terminals working).
- **People**: everyone the terminals know, linked to their Daybook person or not, with suggestions
  for those who aren't; link or unlink in one tap.
- **Terminals**: each terminal's status (working, quiet, never connected) and a setup wizard with
  the exact values for the Hikvision DS-K1T341 web page, each with a copy button, that waits for the
  first face.
- **Settings**: attendance on or off, Telegram (each person's first scan, every scan, or nothing),
  group posts, how long snapshots are kept.
- **The managers' summary of the day** in Telegram at the evening report time: who came, who was
  late and by how much, who is missing without leave, who is still in.
- **Attendance › Today** shows who is in the building now as faces, and the latest scans; the
  timesheet exports as form **T-13** too.

### Fixes
- A terminal connected for the first time sends its whole stored history first (years of
  scans): those scans are now skipped quietly (nothing stored, no attendance, no messages) and the
  terminal's page shows how many; a scan that arrives late keeps its own time and sends nothing.
- Terminals whose firmware starts HTTPS without naming the site get the site's certificate.

## 0.5.1 — 2026-11-09

### New: Face ID terminals (Hikvision)
A module an owner switches on per company (Settings › Modules: **Face ID terminals**). Until then
nothing changes.
- **Your Hikvision face terminal sends every scan to Daybook by itself**: in the terminal's web page,
  HTTP Listening gets the address Daybook gives for that terminal (HTTPS, or plain HTTP for older
  firmware). Faces stay on the terminal; Daybook keeps who, when, which terminal and the snapshot.
- **Everyone the terminal knows is visible**, also people who aren't in Daybook (with the name and
  number from the terminal). People who are in Daybook are **linked automatically** by name (Uzbek
  Cyrillic and Latin alike: "Гулирано" finds Gulirano); a name that fits two people waits for you.
- **Attendance is one switch, on by default**: a linked person's scans check them in and out (the
  first scan in, the last scan of the day out, repeats within two minutes ignored), with lateness,
  hours and the timesheet as before. Off: Face ID only shows who came.
- **Telegram**: the first scan of each person a day reaches the managers with the photo ("Mushtariy
  · 08:00 · Kirish"), or every scan, or nothing; the person's own "Keldingiz: 08:57" when their
  attendance is recorded; branch group posts on request. Stored scans the terminal sends after an
  outage update attendance without messages.
- Snapshots are private files, deleted after 30 days (a setting).

### New: ask the owner bot anything
Type a question to the owner bot ("Bugun nechta vazifa kechikdi?"): with AI on, it answers from
your company's data with the same tools and access as Ask AI in the dashboard, the answer replacing
"Thinking…", with the whole conversation one tap away. Follow-ups within two hours keep the context.

### Groundwork for training (switched off)
The data model for lessons, courses, quizzes, the question of the day, regular checks, the tutor
agent and recognition (points, levels, badges, streaks, kudos), topics on knowledge base pages, page
views, and the permissions `learning.view`, `learning.manage` and `recognition.manage` (managers get
the first two). Nothing is visible until the training release.

### Fixes
- Settings › Modules showed an untranslated name for Assets and equipment.

## 0.5.0 — 2026-11-07

### New: stock and medicines (Money › Stock)
A module an owner switches on per company (Settings › Modules: **Stock**). Until then nothing changes.
- **The medicines catalogue**: name, trade name, active ingredient (INN), form and strength, parts per pack
  ("3 qadoq 1 blister"), Rx, e-prescription, controlled and cold-chain flags, MXIK and registration
  numbers, the mandatory-list and socially significant flags, the reference price; import from Excel/CSV
  with a dry run.
- **Every unit belongs to a batch** (series, expiry date, distributor, cost, retail price) and sales take
  the earliest-expiring batch first (FEFO); quarantined, recalled and expired batches are never sold.
- **Legal prices**: a prescription medicine's batch is never priced above its markup cap (20 %, 10 % for
  socially significant ones) or the reference price; pricing rules, rounding, and price tags to print.
- **Kirim (nakladnoy)**: goods received from a distributor, line by line with series and expiry (or from
  the distributor's Excel file), with warnings (short shelf life, cost jump, a recalled series, over the
  price cap, a branch not licensed for the item); posting opens the payable with the distributor's
  payment terms.
- **Transfers** between pharmacies (the same batches; a short arrival is disputed), **write-offs** with
  approval and the destruction act PDF (uz/ru, the commission, method, place), **blind counts** as tasks,
  **quarantine and recalls** (type one or import the regulator's list: every pharmacy holding the series
  gets a task to remove it).
- **Expiry board** (90 / 60 / 30 days and expired, with their value), a morning digest per step, and on
  the 1st an "Expiry shelf check" task for each pharmacy.
- **Compliance**: the mandatory assortment check, defektura (what customers asked for and you didn't
  have), the prescription log and its PDF, and the controlled-substance register at the pharmacies
  licensed for it (computed from stock movements, monthly close, a discrepancy alert with the reminder
  to report it within 3 days).
- Ask AI and your own agents read stock: find an item, analogs (same active ingredient, form and
  strength), what expires, receipts to post, stock levels, defektura.
- **The pharmacist's screens in the mini app** (Me › Stock, the Home cards, the (+) button): look a
  medicine up by name, active ingredient or barcode (the phone's camera reads barcodes where it can),
  see its batches here, at the other pharmacies and its analogs; the expiry check (mark a batch as on
  the near-expiry shelf, propose a write-off with a photo); incoming transfers ("Received"); the blind
  count; receiving goods from a distributor; defektura; prescription entries.

### New: sales lines from your cash-register software (Money › Sales)
- **Import** the receipts' lines your cash-register program exports (CSV/XLSX), with a saved column map
  per program: matched to the catalogue, taken from stock by FEFO, never counted as money twice (the
  tills stay the money truth), and checked against the tills day by day.
- **The legal price check**: a prescription medicine sold above its cap or the reference price is listed
  and the pharmacy's managers hear about it once a day.
- **24-hour pharmacies**: no "not opened" alerts and no closing time; a till open more than 26 hours alerts.
- **Customers and nasiya**: find a regular by phone at the till, sell on credit or take a payment; at the
  close the nasiya total must match the credit sales; receivables by age (0–30, 31–60, 60+) and morning
  reminders.
- **Invoices** for distributors and sales to clinics: product lines by batch with series and expiry, the
  wholesale price-cap warning, partial payments, void before payment, the PDF (MXIK, VAT, "not an
  electronic invoice") and sending it to the customer's Telegram or as a link.

### New: a qualified pharmacist whenever a pharmacy is open (People › HR › Coverage)
- Choose which positions are pharmacists and the diplomas and certificates they need; Coverage shows
  each pharmacy's week, gaps in red, "Fix in roster"; the roster shows the week's gaps too.
- The pharmacy's head and the owners hear at once when an open pharmacy has no qualified pharmacist
  checked in, or when someone unqualified opens a till; planned gaps two weeks ahead.
- A warning when a pharmacy is marked licensed for controlled substances without that licence on file;
  "Upload my renewed certificate" in the mini app. Runs once HR is on and pharmacist positions are chosen.

### New
- **A recurring bill can give its payer a task** (Finance › Recurring › More: "Also give them a task"):
  one task per bill, due on its day, closed by itself when the bill is paid or skipped.

## 0.4.4 — 2026-11-07

### Fixed
- **Someone who left now gets their final payslip**: publishing it sends the PDF to them in the employee
  bot, with the company, the month and the amount (the app and its notifications are for working
  members only, so it used to reach nobody).
- **An expense claim still waiting when its day's books were closed** can be approved: it is booked on
  the first open day, like depreciation, and keeps the day the money was spent (it could only be
  rejected).
- **The cash forecast** no longer drops the usual distributor payments because of a bank loan or a
  bill due later: only goods and services on credit hold them back.
- **/expense in the bot** shows every category, ten at a time with "More ›" and "‹ Back" (it showed the
  first 12, so categories an owner added never appeared).

## 0.4.3 — 2026-11-07

### New
- **Tell us about your business** (Settings › Company, and a Get started step): a pharmacy, a distributor
  or both, and who you sell to (walk-in customers, clinics, other pharmacies, companies). Modules take
  their defaults from it; it switches nothing on.
- **What each branch is** (Settings › Branches): a pharmacy, a warehouse or an office, and its pharmacy
  facts: open 24 hours, licensed for narcotics and psychotropics, a social pharmacy, in the
  e-prescription area. A 24-hour pharmacy is never "closed" or "day off" on the Overview; it shows
  "Open 24 hours" and is open once a till or a check-in opens it.
- Two new permissions for pharmacy stock: **Look up stock, count, receive goods…** (given to the
  Pharmacist and Cashier roles) and **Keep the controlled-substance register and the prescription log**.
  The stock module itself comes in the next release.

### Fixed (three independent money reviews)
- **Final payslip**: a bonus could be paid twice after a reopened month; a later month that paid a
  leaver in full went unflagged; a dollar salary took the month-end rate instead of the last day's; the
  payroll spreadsheet had no column for unused leave paid out; day counts of 10, 20, 30 printed as
  "1E+1"; the month's payroll figures (Overview, /today, Ask AI) left out people paid by a final
  payslip; the warning about pay for days after the last day now says how to take it back.
- **Fixed assets** (16 fixes): an expense could be capitalized twice; a moved asset's late month never
  reached the P&L; an asset already written down could be deleted; turning depreciation booking off
  still took the purchase out of the P&L; low-value items booked their cost twice; an asset's cost
  could drift from its purchase; a sale's money was dropped when nothing was booked yet; a sale could
  go to any account without Finance rights; an improvement could use another branch's expense; "Turn
  into an asset" showed salaries to people without payroll rights; units-of-output assets without a
  life never depreciated; the tax book kept depreciating sold assets; a capitalized pending expense
  could be rejected; a void could race the asset made from it; writing off lost equipment at offboarding
  could fail silently; declining balance nearly doubled after a pause or an improvement.
- **Money planning** (9 fixes): pressing Pay twice on a recurring bill (two people, a stale dialog or the
  bot's button) paid the next month too; paying the VAT or turnover tax bill paid payroll's withheld
  income tax first; merging a category used by a bill, budget or claim failed; a budget at 99.5 % read
  "over"; a claim paid from company cash someone holds was always booked in so‘m; the depreciation
  categories were offered for expense claims; voiding a claim's waiting entry left the claim stuck; a
  so‘m bill paid from the dollar safe was booked in dollars (now refused); a branch head could read
  another branch's recurring payment in History.
- The payslip table's money columns fit their amounts (a prorated amount ran into the next column).
- Licences ending within their warning days show an amber pill under "ending soon".
- In the demo, the person who left is hired on the day they joined, not the day they left, so the
  final payslip pays their October days.

## 0.4.2 — 2026-11-07

### New: the final payslip for someone who leaves (Payroll)
- The offboarding wizard has a **Final payslip** step (for people who manage payroll): a preview of the
  last pay (the days worked through the last working day, other pay, fines, advances deducted in full,
  the net or what the person would still owe) and two answers: "Prepare the final payslip" and "Unused
  leave days to pay out".
- When the person leaves, a **draft final run** is made for the leaving month and payroll managers hear
  about it in the owner bot. Unused leave is paid at the average day of the last months' regular pay
  (12 months and calendar days by default: Settings › Payroll › Leaving, to confirm with your accountant).
  It is finalized, published and paid like any run; its PDF says "Final payslip".
- The month's regular run skips the person (a draft moves their payslip over; an already finalized one
  leaves only the payout and what is still open). When the pay can't cover the advances, the rest stays
  as money the person owes in Finance.

## 0.4.1 — 2026-11-07

### New
- **Licences and permits** (Money › Assets › Licences): the pharmacy licence, the controlled-substances
  licence, the lease, fire safety and sanitary approvals, the cash register's registration, insurance,
  each with its branch, number, issuer, end date, the scan and who is responsible. The owner bot warns
  from its warning days ahead (60 by default), a week before and when one has expired.
- **Jihozlarim (My equipment)** in the mini app: what the company gave you, with "Qabul qildim" to confirm
  you have it, a card on Home while something waits, and the bot's "you were given…" message opens it.
- **Ask AI and your own agents read fixed assets**: how much depreciation this year, what needs a service
  or an instrument check, what to replace soon, which repairs approach a new one's price.
- `/today` in the owner bot says what the equipment needs: services and instrument checks due, warranties
  and insurance ending.

## 0.4.0 — 2026-11-07

### New: fixed assets and depreciation (Asosiy vositalar va amortizatsiya)
A module an owner switches on per company (Settings › Modules: **Assets and equipment**). Until then
nothing changes for anyone.
- **The register** (Money › Assets): every fridge, air conditioner, shelf, till, thermometer, the courier's
  scooter and the renovation of a rented pharmacy, with its inventory number (AV-0001), branch, who holds
  it, its cost, what it is worth today and last month's depreciation; the totals on top, an Excel export,
  search in the command palette.
- **Depreciation month by month** by the four methods of NSBU No. 5 (straight line, double declining
  balance, sum of the years' digits, units of output), from the 1st of the next month or from the day it
  is put into service (the company's policy). An improvement added to the cost, a write-down, a new
  useful life or residual value, and mothballing apply from the first month not posted yet; posted months
  never change.
- **Profit tells the truth**: an expense that bought equipment ("Turn into an asset") leaves the P&L, and
  its depreciation comes back month by month as a cost that moves no money (one Finance row per month
  and branch). Selling or writing an asset off books what it was still worth and the money of a sale, so
  the P&L shows the gain or the loss. Equipment bought before the app keeps its earlier months in the
  old books, or takes their sum.
- **Each asset's page**: its value over its whole life (posted and planned), the schedule by year, the
  **tax book** (straight line at the Tax Code's annual maximum rates, art. 306) and its difference from
  the books, upkeep with days left, who held it when (confirmed by them in the app), photos and documents,
  the timeline, and a **QR label** to stick on it.
- **Reports**: depreciation by category or branch for any year, and the movement of fixed assets
  (at the start, in, out, depreciation, write-downs, at the end).
- **Planning**: replacements due in the next three years by quarter, at today's prices grown by
  inflation; "repair or replace?" when repairs near a new one's price; money sitting idle in storage or
  mothballed; old assets still working for free; upkeep coming up; things given out that nobody confirmed.
- **Upkeep reminders** in the owner bot (a warranty ending, a service due, an instrument check due or
  overdue, insurance ending), **inventory counts** per branch (found, damaged, missing), and an
  **offboarding** step: what the leaver holds is handed back, written off as lost or left with them.
- Starter categories for a pharmacy with their useful lives, Tax Code groups and rates (to be confirmed
  by the company's accountant).

### New: your own AI agents
- **New agent** on AI › Agents: start from one of eight examples ("Kechki hisobot", Monday's best of the
  week, daily attendance at 10:00, the week's biggest expenses, documents running out…) or write in your
  own words what it should do; pick when it runs, who gets it and what it may read. It runs on Haiku with
  its owner's rights and branches, and sends one short message per person in their language (or to a
  group).
- Each has its own page like the built-in agents (its chibi in the colour you pick), Run now (10 a day),
  pause, edit and delete; at most 10 per company. Nothing is sent when AI is off or the budget is spent, and
  an agent whose owner left or lost access pauses itself and says why.

### New: money planning (Finance)
- **The tax regime** (turnover tax, VAT 12 %, simplified VAT 6 %) with the turnover-tax threshold tile,
  and a **tax calendar** per regime (due days to confirm with your accountant).
- **Recurring payments**: rent, utilities and the like as reminders or booked by themselves, moved off
  holidays, each due date once. **Upcoming payments** in one calendar.
- **Budgets** per category and month with alerts at 80 % and 100 % and "copy last month".
- **Payables**: pay several distributors' debts at once; credit notes on a debt.
- **Expense claims**: staff send a receipt with `/expense` or a `#xarajat` photo in the bot or from the
  mini app's (+); approved claims are paid back through payroll or in cash.
- **Cash forecast** for 30, 60 or 90 days with its low point and the first day below zero.
- Five pharmacy categories for every company with Finance (marketing bonuses, insurance fund
  reimbursements, licences and certificates, destruction services, instrument checks).

### New: storage readings and the temperature log
- A routine can ask for readings (fridge and room temperature, humidity) within an allowed range: staff
  type them in the bot or the mini app; a value out of range needs a note and alerts the people who check
  it at once, and a recheck within two hours closes the alert. "One of us does it" routines close their
  colleagues' copies.
- **Set up storage readings** for a branch in one go (fridges 2–8 °C, the room 15–25 °C, humidity ≤ 60 %,
  at 09:00 and 20:00 by default), each routine's journal with a chart of the allowed band, and the branch's
  **monthly temperature and humidity log as a PDF** for inspectors. `/today` in the owner bot lists what was
  out of range and what nobody took.

## 0.3.2 — 2026-11-03

### New: every AI agent gets its own page
- A tap on an agent (AI › Agentlar) opens its page instead of a side panel. At the top, its chibi sits at
  a desk in a little pixel room: it types while the agent works (its screen fills with what it did), watches
  the screen while it waits, and sleeps on the desk when the agent is off. The window shows day or night by
  the company's clock; a tap on the chibi makes it send hearts.
- Below: the last and next run, tokens and cost this month, then **Nima qildi** (its activity),
  **Ichki jurnal** (every run with its time, result, tokens and cost, and every Claude call), **Tokenlar**
  (30 days of input and output tokens and its share of the company's AI spend), **Keyingi ishlar** (its next
  runs and what it expects) and **Sozlamalar**. Costs and error texts are shown only to people who manage AI.
- Every scheduled run is now logged (the newest 200 per agent).

## 0.3.1 — 2026-11-03

### New: the employee side of HR and payroll (mini app)
- **Maoshim (My pay)**: this month's pay so far and the month's estimate with its parts, the bonus rules'
  progress ("2 ta kechikish qoldi — bonus saqlanadi"), payslips with every line, the PDF and "Oldim" once paid,
  bonuses and fines with their reasons (a fine can be disputed once, and the answer shows), and advances
  (asked for within the allowed amount, cancelled while undecided, repaid month by month).
- **Hujjatlarim (My documents)**: the contract with its PDF and "Tanishdim", documents with their end dates
  (a scan can be uploaded), one's own details (pay card and IDs shown masked) and up to three emergency
  contacts.
- **Intizom (My record)**: warnings and reprimands in a calm tone: read, acknowledge, explain once.
- The bot's notices about payslips, pay and records open the right screen.

### Changed
- The HR assistant shows, and comes on, where the company has HR or Payroll: its payroll check before pay
  day and its bonus suggestions are payroll's.
- The bot's /pay says "Hozircha qo‘lga tegadi", the app's word for the same number.

### Fixed
- Dates in another year show their year in the mini app.

## 0.3.0 — 2026-11-02

### New: HR and payroll
Two modules an owner switches on per company (Settings › Modules: **HR** and **Payroll**). Until then nothing
changes for anyone.
- **HR** (dashboard › HR): an overview of what needs doing (headcount and its trend, documents to renew,
  contracts ending, probations ending, birthdays this week, each with a one-tap action); every person's HR
  card (passport, PINFL and payout card stored encrypted and shown masked, opened only with the
  "sensitive" permission and audited; emergency contacts; hire date); **documents** with expiry dates, a
  check of who lacks what by position (medical book, diploma, certificates…) and private scans;
  **contracts** made from templates with placeholders (`{{employee_full_name}}`, salary, dates…) or from an
  uploaded scan, with renewals, probation, termination, a PDF and the employee's "I have read it";
  **celebrations** (birthdays and work anniversaries) posted to the team group. HR watches expiry dates and
  tells the people who manage HR ahead of time (30 days for documents and contracts, 7 for probation),
  a week before and on the day, once each.
- **Discipline** (dashboard › HR › Discipline): warnings and reprimands in pharmacy categories (storage,
  dispensing errors, prescriptions, expired sales, stock shortages…), with evidence, the employee's
  acknowledgement and explanation, a suggested next step from the last six months, and "also propose a
  fine" that goes to payroll as a proposal. Suspensions with an end date or until further notice, and
  reinstatement.
- **Payroll** (dashboard › Money › Payroll): pay setups per person (monthly, daily, hourly; changes are
  dated, months already paid are locked); a month's run worked out from attendance, leave, holidays,
  overtime and night hours, task rates, bonuses and fines, advances and the deductions cap, with every
  line explained; finalize, reopen, publish payslips (bot message with a PDF), mark paid from finance
  accounts, xlsx export. **Bonuses and fines** are proposed and approved (one or many), employees can
  dispute a fine; **rules** propose them automatically (on-time %, lateness, sales…) with a preview of
  who would get what; **advances** are requested, decided, paid and repaid over months. Finance gets the
  salary, advance and tax rows by itself. Shipped rules start switched off; taxes are off by default.
- **The HR assistant** — a fifth AI agent with its own chibi (green, in a tie, with a clipboard): the HR
  morning digest for the people who manage HR, payroll readiness before pay day, and (opt-in) monthly
  bonus suggestions that a person approves. Runs on Haiku.
- Payroll's money logic went through an independent review before release (ten fixes, each with a test).
  Not in this release: the final settlement for someone who leaves (last pay with unused leave paid out),
  which is still done by hand.
- Coming next: the employee side in the mini app (my pay and payslips, my documents and contract, my record).

### Also since 0.2.0
- **Voice notes in seconds**: speech goes to OpenAI's gpt-4o-transcribe (Uzbek included), with our own
  Whisper server as the fallback.
- **Claude's little helper** on AI › Agents and a chibi for every agent: they react to what happens
  (voice notes, late and finished tasks), walk with you to every page (switch "Har sahifada"), with many
  faces and little dances. Dashboard only.
- A one-time survey in the bot let everyone pick their branch, department and job title again.

### Fixed
- **"Are you sure?" dialogs ran nothing** for actions passed through them: archiving an account, writing
  off or cancelling a debt, rejecting or voiding a transaction, locking a period, deleting a category and
  the attendance record actions now work again.
- A person's page keeps its own Suspend button for companies without HR.
- Contract and payslip PDFs show inside the dashboard's preview (they were blocked from framing).

## 0.2.0 — 2026-11-02

### New: AI that works for the team
- **Tasks by voice.** A manager or head sends the bot a voice message ("Alisher, ertaga soat 10 gacha
  muzlatgich haroratini tekshirib, rasmini yubor. Bekzod, bugun kechqurun kassani sanab qo‘y") and gets back a
  card with the tasks it understood: what, for whom, when, urgent, photo needed. One tap gives them out through
  the usual task flow. Works in the employee bot, the owner bot, the mini app's (+) sheet (a mic) and the
  dashboard's New task dialog ("Dictate"). Typed instructions work the same way ("Smart add").
- **Speech to text on our own server.** Voice is written down by a Whisper service that runs next to the app
  (no outside key). Uzbek goes to a model trained on Uzbek speech (Tashkent dialect included); Russian and
  English to Whisper large-v3. A hosted service (OpenAI, Groq) can be used instead from the settings.
- **Without a Claude key it still works**: a built-in reader finds the people, dates ("ertaga 10:00",
  "до пятницы"), urgency and photo requests. With `ANTHROPIC_API_KEY` set, Claude reads the instructions instead
  and also unlocks Ask AI and the photo checker.
- **AI agents** (dashboard › AI › Agents), each with a switch, its schedule and what it did:
  - *Voice tasks* — turns voice notes into tasks; with "auto-create" on, it gives them out at once (with Undo).
  - *Deadline watcher* — tells whoever gave late work, once per task, and never twice with the reminders.
  - *Morning plan* — on workdays, each head and manager gets their team's day.
  - *Photo checker* (opt-in, needs Claude) — reads a proof photo (a fridge thermometer, a shelf) and leaves a
    note for the reviewer.
- **Activity** shows live what the agents did; **Voice notes** keeps who said what, the recording, the transcript
  and the tasks it made; **Ask AI** answers questions about the company's own data (tasks, people, attendance,
  sales…) with links to the records, never more than the person asking may see; **Settings › AI** holds the
  owner's consent, the monthly budget and what the AI may read.

### Fixed and polished
- **Mini app**: hover colours no longer stick after a tap on phones; the offline notice no longer covers the
  title; My team, page headers and segmented controls are one consistent design; calendar days a finger wide;
  closing the till and payouts can't be sent twice; proof photos show whole; buttons follow Telegram's theme; a
  launch that fails says why; dates without a time show the right day in every time zone.
- **Dashboard (also inside Telegram)**: Telegram's Back closes the open sheet first; phone sheets keep their
  header buttons; lists turn the page again; money edits keep their description, receipts and tags, and cash
  totals add up; a new company can be created by someone with none yet; knowledge saves never overwrite a
  colleague; the Gantt chart scrolls with a finger instead of moving dates; no hover-only controls or zooming
  into fields on touch screens; exports download inside Telegram; one request per tap; searches wait for a
  pause in typing; Uzbek wording without glued case endings.
- **Bots**: titles and names with `<` or `&` no longer break messages (a proof photo caption was refused);
  texts longer than Telegram allows are cut neatly instead of lost; the bot's New task only takes a person
  from its own picker (a forged pick showed a name from another company); voice cards, the deadline
  watcher and the morning plan write dates in the reader's language; a tap on an old message says so
  instead of "Something went wrong"; the owner bot answers /help and anything typed; "More time"
  answers and finished cards no longer repeat the whole card or squeeze three buttons in a row; My team
  shows deadlines as the cards do; Russian says "просрочено" for late work.
- **Times everywhere in 24 hours**: one date and time picker in the app's own language replaces the
  phone's (which showed "05:00 AM" and "11/04/2026" on English phones).
- **AI safety, from an independent review**: a forged button can't open someone else's voice note; the
  morning plan never names a colleague's personal tasks; a Cancel during reading is final; "+1 hour" only
  for tasks the person may change; the activity feed keeps to the reader's branches; Ask AI re-checks the
  budget before every call and never sends phone numbers or usernames; one broken agent setting can't stop
  the others; two close names ("Dilshod"/"Dilshoda") are asked about, not guessed. The speech service
  refuses audio over 5 minutes and the web server refuses uploads over 100 MB.

### Faster
- Mini app: the first screen loads about a fifth less code (entry 142 → 116 KB gzipped); screens load on demand.
- Fewer database queries per request: the dashboard's task board 50 → 22, the mini app's summary 14 → 11, a
  person's page in My team 29 → 22; the morning digest job no longer grows with the number of people.

### Under the hood
- Every API route is tested with another company's ids (nothing leaks), every owner write as someone with only
  dashboard access, every mini app write as a new employee; every message the tests send is checked against
  Telegram's rules; every scheduled job runs through a day with hostile text.
- Dead code removed; duplicated helpers merged (one error handler for both bots, shared date helpers, one
  company id helper in the dashboard, shared task form pieces in the mini app).
- The release number lives in pyproject.toml; `/health/` and the API schema report it, and the mini app shows
  it on Me.
