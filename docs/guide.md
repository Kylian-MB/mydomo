# MyDomo: the guide

MyDomo is a generic, self-hosted AI assistant. He is called Domo until a person
gives him the name they like. You run it on your own
hardware with Docker Compose, talk to it from a web page, and keep control of
your data and of your API keys: model keys live in an encrypted vault that the
assistant's core process can never read.

*Une version française est disponible dans [guide.fr.md](guide.fr.md).*

**What it does today**: you install it on
a server, create the owner account, choose the AI model it talks to (Anthropic,
OpenAI, Google, or any server that speaks the OpenAI API, such as one running
on your own network), and chat with it in a web page, from a computer or a
phone. The assistant keeps the people of the household himself: the people you
live with, your guests, and those who matter to the household, with or without
an account. Whoever has an account has their own conversation. The assistant
can now do a few things: leave a note for someone, invite people and change
their role, make roles of his own, give and lock access, help the owner change
the model's key. For each action, his code decides at once what it can: what
anyone in the room could do by hand, what is yours, what you were given, what
is locked. When the code has no rule, the assistant's judge says whether to do
it, to ask first (a yes, or a proof that it is you), or not to.
People can sign in with a passkey instead of their password. Every important action is written to a tamper-evident audit
log that the owner can read. Everything you read is the assistant's, for you, in your
language: he starts from default phrases in English and in French, and rewrites
them when he has a reason to (see
[The assistant writes everything](#the-assistant-writes-everything)). He remembers from one
conversation to the next, knows the time, and can set himself plans to talk to
you again on his own (see [Memory and time](#memory-and-time)). When he has no
way to do something, he can write himself a small program, run it at once and
keep it as a tool of his own, which runs apart in a sandbox with no network and
keeps its data in a base of its own (see
[The assistant makes himself tools](#the-assistant-makes-himself-tools)). On his page,
you can also talk to him aloud and hear him answer (see
[Talking to the assistant aloud](#talking-to-the-assistant-aloud)). He knows the
house too: its rooms, its devices and who is where, heard as it changes, with a
first tool shipped by the project to connect Home Assistant, or one he builds
himself (see [The house and the library](#the-house-and-the-library)). More tools
and other ways to talk to the assistant come in later iterations.

## Requirements

- A server (or any always-on computer) running **64-bit Linux**.
- **Docker 28 or later, with Docker Compose** (check with `docker version` and
  `docker compose version`). See [docs.docker.com/engine/install](https://docs.docker.com/engine/install/).
- `git`.
- An account with an AI provider and an API key, or an OpenAI-compatible server
  on your network. The assistant does not include a model to talk with (only a small
  one to find his memories by their meaning).
- About 3 GB of free disk space for the images (the core's alone weighs about
  1.2 GB, because of the small local model). The core alone uses about 760 MB
  of memory once that model is loaded: that is what was measured. The other
  services need much less; leave some room. The sandbox where the assistant's own
  tools run is capped at 1.5 GB of memory (four runs of 256 MB at once at the
  start, and its launcher; the assistant may change both, never past that cap): it
  reaches that only when its tools are busy.
- For the voice (see [Talking to the assistant aloud](#talking-to-the-assistant-aloud)):
  about 600 MB more for the image of the speech service, and, at its first
  start, about 1.1 GB of open models it downloads (about 2.9 GB with a graphics
  card). Its small models take little memory (on the PC they were tried on:
  about 130 MB to hear, 430 MB for the voice, under 50 MB to recognise voices).
  A graphics card (NVIDIA) is optional: with one, it can use better models. A
  microphone on the device you talk from.

## Install

```bash
git clone <repository-url> domo
cd domo
cp .env.example .env
```

Open `.env` in a text editor and set **`DOMO_SITE_ADDRESSES`** to the address
you will type in the browser to reach the server: its address on your network,
such as `192.168.1.10` (on Linux, `hostname -I` lists the server's addresses).
You can add its name too, separated by a comma: `192.168.1.10, domo.local`.

- **Put the address you will actually use first**, and make it an IPv4 address
  if you open the page by IP address. A browser that opens a page by IP address
  tells the server no name, and only the first IPv4 address of the list then
  gets its own certificate. Any other address of the list, and any address not
  in the list, will show a certificate warning even after you have trusted
  The assistant's certificate.
- IPv6 addresses are not supported in this list yet.

The other settings have sensible defaults:

| Setting | Default | Meaning |
| --- | --- | --- |
| `DOMO_SITE_ADDRESSES` | `localhost, 192.168.1.10` (in the example file) | The names and addresses the page is opened with. **Change it.** Passkeys work on the names of this list only (see [Passkeys](#passkeys)). |
| `DOMO_HTTPS_PORT` | `8443` | The port of the page (HTTPS): the one people type in the address. |
| `DOMO_HTTP_PORT` | `8080` | Only redirects to the HTTPS port. |
| `DOMO_BIND_ADDRESS` | `0.0.0.0` | The server address the two ports are published on: `0.0.0.0` for all of them, `127.0.0.1` for this machine only. |
| `TZ` | `UTC` | The time zone of the services, for example `Europe/Paris`. |
| `DOMO_CORE_NET_PREFIX` | `10.247.81` | Advanced, see below. |
| `DOMO_LAN_NET_PREFIX` | `10.247.80` | Advanced: the same for the network the ports are published on. |

Then start everything:

```bash
docker compose up -d
```

The first start builds the images, which takes a few minutes. Give the services
a few more seconds, then `docker compose ps` should list `core`, `db`, `edge` and
`gatekeeper` as `healthy`. (`init`, which creates the instance's secrets the
first time, runs once and exits: `docker compose ps` does not list it, and
`docker compose ps --all` shows it as exited, which is normal.)

### If the internal network collides with yours

The services talk to each other on a private network of their own,
`10.247.81.0/24` by default. If your home network already uses that range (it
is rare), `docker compose up` stops with an error that mentions overlapping
addresses (for example `networks have overlapping IPv4`, or `Pool overlaps with
other one on this address space` with older Docker versions). Choose the first
three numbers of another free range, add the line below to `.env`, and start
again:

```bash
DOMO_CORE_NET_PREFIX=10.247.82
```

```bash
docker compose down
docker compose up -d
```

## The setup code

The first time, whoever opens the page could claim the new instance by creating
its owner. To make sure it is you, the assistant writes a one-time **setup code** in
its logs, which only the person who runs the server can read:

```bash
docker compose logs core | grep "setup code"
```

You will see a line such as `The assistant setup code: XXXX-XXXX-XXXX`. If several
such lines appear (the assistant was restarted), use the last one: each start replaces
the previous code. After
ten wrong codes in fifteen minutes the page refuses any code for a while;
restarting the core (`docker compose restart core`) gives a new code and resets
the count.

## First access

On any device on the same network, open `https://<address>:8443`, for example
`https://192.168.1.10:8443`. (Opening it with `http://` and port `8080` sends
you to the HTTPS page.)

### The browser warning

The first time, the browser says the connection is not private (Chrome:
`NET::ERR_CERT_AUTHORITY_INVALID`, Firefox: "Warning: Potential Security Risk
Ahead"). This is expected: the page is encrypted with a certificate that your
own server issued with its own certificate authority, which no browser knows
yet. No outside company issues this certificate or sees it. (What you write in
the chat is, of course, sent to the model provider you choose.)

You have two choices:

- **Continue anyway** (Advanced, then Proceed). Quick, but you will see the
  warning again on each device, and again whenever the browser forgets your
  choice.
- **Trust the authority once on each device**, so that the page opens with a
  lock and no warning. Download the certificate at
  `https://<address>:8443/ca.crt` (accept the warning for that one download),
  then install it as below. Only do this on your own devices: the certificate
  makes a device trust whoever holds the authority's key, which is your server.

Optional check that the file is really your server's: compare its SHA-256
fingerprint, shown by your device when you open the file, with the output of
`docker compose exec -T edge cat /data/caddy/pki/authorities/local/root.crt | openssl x509 -noout -fingerprint -sha256`.

The names in the certificate are those of `DOMO_SITE_ADDRESSES`; the device
must open the page by one of them.

**Android.** Open `https://<address>:8443/ca.crt` in the browser and save the
file. Then Settings, Security (or Security and privacy), More security
settings, Encryption and credentials, Install a certificate, CA certificate.
Confirm "Install anyway" and pick the file. The menu names vary a little between
Android versions and makers.

**iPhone and iPad.** Open `https://<address>:8443/ca.crt` in Safari and allow the
download of the profile. Open Settings, then "Profile Downloaded" (or General,
VPN and Device Management), and install it. Then Settings, General, About,
Certificate Trust Settings, and switch on full trust for the certificate
("Caddy Local Authority").

**Windows.** Download `ca.crt` and double-click it. Choose Install Certificate,
then "Place all certificates in the following store", Browse, "Trusted Root
Certification Authorities", and finish. Restart the browser. Firefox has its own
list: Settings, Privacy and Security, View Certificates, Authorities, Import
(and tick "Trust this CA to identify websites").

**macOS.** Download `ca.crt` and double-click it to add it to Keychain Access
(the login keychain is enough). Open the certificate in Keychain Access, expand
Trust, and set "When using this certificate" to "Always Trust". Firefox has its
own list, as on Windows.

**Linux.** On Debian and Ubuntu:
`sudo cp ca.crt /usr/local/share/ca-certificates/domo.crt && sudo update-ca-certificates`.
On Fedora and Red Hat:
`sudo cp ca.crt /etc/pki/ca-trust/source/anchors/domo.crt && sudo update-ca-trust`.
Firefox, and Chrome or Chromium, keep their own lists: import the file in their
settings (Certificates, Authorities).

### The first launch

The page then leads you through two steps:

1. **Create the owner account.** Type the setup code, your name, a username
   and a password of at least 8 characters.
2. **Choose the model.** Pick the provider (Anthropic, OpenAI, Google, or
   another server that speaks the OpenAI API), and for a server of your own
   its address (for example `http://192.168.1.10:11434/v1`;
   `localhost` would mean the assistant container itself, not your server). If the
   provider needs a key, the assistant shows a form from its secret vault: type or
   paste the key **there**. It goes from your browser to the vault and never
   through the part of the assistant that talks to you. The assistant then asks the model one
   short question to check that everything works.

These two steps are in English or in French, as your browser asks. As soon as
the key works, you land in the chat: nothing to wait for. Your browser's
language becomes the language of the house. The owner can read the audit log
at `https://<address>:8443/audit`, and see the household at
`https://<address>:8443/household`.

## The household

The assistant is shared by the people you live with. You, the owner, set it up.
After that, the assistant keeps the people of the household himself, from what
he is told, hears and reads: he asks you as little as he can. Whoever has an account
has their own password and their own conversation: the assistant shows it to
nobody else, not even you.

Everything goes through the chat, in your own words: "invite Alex as an
adult", "invite Sam as a guest for a week", "Alex is an adult now", "my parents
come on Saturday". There is no form to fill in.

- **The people of the household.** For each person who counts, the assistant
  keeps a record: their name as the household says it, whether they live here,
  come by, or never come, whether they are a child, their role, and what they
  are to the others ("Paul's friend", "Dana's mother"). Two records may
  have the same name. He opens one for whoever lives here, comes, will come or is
  given access, and, if he judges so, for someone who matters to the household and
  keeps coming up; never for a name said in passing, which stays a memory. What
  he knows of a person stays in his memory, tied to their record. A record gives
  nothing by itself.
- **An access is not an account.** An access is the right to use the assistant;
  the record carries it, through its role and what was given to that person
  (see [Who may do what](#who-may-do-what)). An account (a username, a password,
  passkeys) is only the way to talk to him on
  one's own device: the people who live here get one, and anyone else when you
  ask, or when the assistant judges it useful (he then tells you). The
  assistant can give access to someone, or take it back, on his own when he
  judges it right. "Give my partner and her children access": if he does not
  know them yet, he notes a **promise**, and keeps it the day he recognises them,
  without asking again; when he doubts, he waits. Only your promise is an order:
  someone else's is a request he judges when the time comes. A promise can say
  how long ("when Sam comes, he may stay as long as he likes"): it is kept as
  said.
- **Roles.** There are four kinds of people: the owner, adults, children and
  guests. The owner is not a role anyone gives: there is only one, and the role
  passes only by hand-over (see below). The three others are **starting roles**:
  each one is a named bundle of accesses, kept in the database, and each person
  holds the one of their kind. At the start, a starting role gives what that
  kind of person could already do without being weighed: talking with the
  assistant, keeping and searching his memory of them, setting plans, using his
  tools; adults and children may also see who is in the household. A person
  can hold several roles at once. Inviting, giving a role, removing or bringing
  back someone, and every other change to the people of the household, are in
  no starting role: you do them, and anyone else asks the assistant, whose judge
  weighs it.
- **The roles the assistant makes.** When he needs one ("best friend",
  "neighbour", "nanny"), the assistant makes a role, gives it a name, changes it,
  and deletes it: whoever had it goes back to what the role started from. A role
  nobody has any more goes by itself. A role a waiting promise names stays, and
  one that holds a line you said yourself goes only when you ask. Each one
  starts from an adult of the household, a child, or someone passing by, and
  adds or takes away what he judges right. It never holds what is yours alone
  (your directives, your successors, handing over your role, the level of the
  models, the house's settings, sharing a house account). It does not give the
  spending limits either, nor the changes to people and roles, nor what the
  assistant does not have himself. You can still open the changes to people
  and roles to a precise person yourself, by giving them that access.
- **Inviting someone.** An invitation gives someone an account. You and the
  assistant invite; anyone else asks him, and his judge weighs it. When it
  judges that you should agree first, the invitation waits for your yes. He may
  also invite someone on his own, someone passing by included: you are then
  told. A person gives the link again, or cancels, an invitation they made; one
  the assistant made, others may ask him, and he judges; you, any. Once it
  is done, the card under the assistant's reply shows the invitation's
  link, **only that once**: send it yourself, by message or by email. If the
  assistant has a tool that can write to the person's address, he can send it
  himself: the link goes into the message without him or his tool ever seeing
  it. The link works once, for 7 days. The person opens it, finds a username
  already proposed, chooses a password, and lands in their own chat; if the
  assistant already had a record for them, the account joins it, with what he
  knows of them. When someone else says yes to an invitation a person asked
  for, the link is for the person who asked: a "Show the link" button on
  their card shows it, once, to them alone. If they say yes themselves, it is
  shown to them at once, as it is to the owner. Lost the link, or it never
  arrived? While the invitation waits, ask the assistant for it again ("send me Sam's
  link again"): he makes a new one at once, shown once like the first, and the
  old one stops working. The invitation keeps its role, its stay and its end
  date. When someone must say yes first, the old link stops working at that
  yes, and the new one waits behind the "Show the link" button of the card of
  the one who asked. If someone other than you asks for the link again, your own
  "Show the link" button, if it still waited, no longer gives a link: the new
  one is theirs to send. You, and only you, can ask to see a link that waits for
  someone else ("show me Dana's link"): it is shown to you once, and that person
  is told.
- **Guests.** Any length of stay is accepted, from one day up, and a stay may have no
  end. When nothing is said, a guest invited with an account stays 30 days;
  that is only a default. A longer stay, or one with no end, is your order or the
  assistant's judgement. For a guest without an account, the assistant judges
  when they have left, and can give them access again at their next visit.
  Someone who becomes a guest later gets a stay the same way. A guest may stay
  longer or shorter than planned: "Sam is staying until Sunday after all", "Sam
  leaves tomorrow". The new stay counts from now, and the card says the new end
  date.
- **An end for an adult too.** Anyone's access can end at a date, not only a
  guest's: "invite Dana as an adult for three days", "Dana's access ends in
  three days". The end can be lifted before it comes ("finally Dana stays"):
  she then stays with no end.
- **Changing a role, removing someone.** Ask the assistant. Removing someone closes
  their account at once and signs them out everywhere; what they wrote is kept.
  An invitation that is still waiting can be cancelled: its link stops working.
  The accesses given to that person alone end as soon as they leave; whoever
  may give them can give them again later. When you remove someone, it is one of
  your directives (see below): the assistant never gives them anything back on
  his own. Someone who left on their own, or whom the assistant removed, is
  under no directive: he may bring them back.
- **Leaving the household.** Anyone can ask the assistant to leave: "remove me from the
  household". A guest can leave early that way. It is their own business, so
  nobody else's yes is needed, unless a lock says so (an "ask me first" you set
  on a child's leaving, say). The owner never leaves that way: they hand their
  role over first. Removing someone else stays yours; anyone else asks the
  assistant, and his judge weighs it. Nothing is erased, and the person can come
  back (to be forgotten, see "Forget me" below).
- **Bringing someone back.** A person who was removed, or a guest whose stay is
  over, can come back: ask the assistant "bring Alex back". The assistant judges whether
  to ask for a yes, then the card shows a link, once, as for an invitation. The
  person opens it, sees "Welcome back", keeps the username they always had and
  chooses a new password. Their old password and passkeys no longer work, and
  nothing of their old access works until they have used the link. What they
  wrote is still there. The accesses given to them personally do not come back
  with them: the card says which they were, and the owner gives back those they
  want. If two people who left had the same name, the assistant asks
  which one. If the person lost their link, "make Alex's link again" makes a new
  one, with a single yes: the old one stops working, and the card says so.
  Someone you removed comes back only on your own word, which lifts your
  directive.
- **Your directives.** Three orders of yours on the people of the household come
  before anything the assistant judges; you alone give them and lift them.
  "Don't make new people": he opens no record and gives no access to anyone
  new; the records already there do not move. If you add "don't keep them
  either", he keeps nothing more tied to new people's records. "Take away
  Sam's access": all their accesses end at once, their sessions and devices are cut, the record stays,
  and the assistant never gives them anything back. "Refuse Tom": the same,
  before Tom ever had anything; it works for someone he does not know yet too,
  from a description. A directive can have an end ("during Saturday's party")
  or an exception in words ("except the family"), which the assistant judges.
  Someone invited before you said "don't make new people" who opens their link afterwards:
  the assistant weighs at once whether your exception covers them, from what the
  house knows of them (a name alone says nothing, and in doubt the link stays
  stopped). Either way, you are told at once. You can also tell him "accept", "give access to", "make an account for",
  "send them the link": he does it with what he has.
- **Your two rules.** "Tell me each time you give access to someone new": a
  message then always reaches you. Without it, the assistant judges whether to
  tell you, and may suggest the rule the first time he gives access on his own.
  "Guests come with their own key": see
  [Models and the budget](#models-and-the-budget).
- **When he gets it wrong.** The assistant puts two records of one person
  together as soon as he understands it ("Grandma and my mother are the same
  person"), and can split them again for **90 days**: that is how long he keeps
  what came from each. A split is judged like any act of his, and never gives
  back an access you took away. When a record is put together with yours, what
  he learnt of its voice stays apart: someone put with you by mistake is never
  heard as you. He erases a record opened by mistake. When someone is not
  who he thought, he takes back at once the access given by mistake and tells
  you what was open, since when, and what they did meanwhile. One sentence is
  enough to correct him ("he is not my brother, he is the neighbour"), and he
  keeps the lesson.
- **"Forget me".** Anyone can ask the assistant to forget them, even someone who
  lives here and has access, without your yes. Since it cannot be undone, he
  says once what it means, then does it: their accesses end, and their record,
  their links, nicknames and trust, the memories about them, their
  conversations and their account are erased. You are told afterwards. You are
  never forgotten yourself. If you had refused someone or taken their access
  away, that directive stays, with a short description to know them again. A
  lock you set on them ("Tom never opens the garage") stays too, in your own
  words and with their name: if someone of that name comes later, the assistant
  sees it and judges whether it is the same person.
- **Someone without an account.** Someone without an account can talk to him
  aloud (see [Talking to the assistant aloud](#talking-to-the-assistant-aloud)),
  or go through someone of the household ("put some music on for Tom"). It is
  then that person's request, decided with their access; Tom's record only gives
  the assistant the context.
- **Several actions in one sentence.** When a sentence asks for actions that
  depend on each other ("give my role to Alex, then remove me"), the assistant makes
  **one request**: one card that lists the steps in order, and one yes for all
  of them (1 to 20 steps; beyond that, the assistant makes several chains). Actions
  that do not depend on each other are not chained: he does them one by one, as
  usual. When the chain is asked for, the code looks at each step: a step it
  refuses refuses the chain, an "ask me first" asks the one who set it, and when
  the code has no rule for one step at least, the judge reads the whole chain
  once. After the yes, the steps run in order, and each one is checked again by
  the code as it comes: the base and a lock set since win. Each step is decided
  with the facts of the moment you asked: who you were, where you were, and the
  accesses given to you then. So after "give my role to Alex", the step "remove
  me" is still yours to ask, and an access given to you since opens nothing
  more.
  - **Changing a chain.** A chain that waits for its yes is changed like any
    request: "yes, but give her 5 days instead of 2". The assistant gives the whole chain
    back as he understood the change, and asks if he is not sure. If your yes in
    words is enough for the changed chain, it runs at once; if not, a new card
    replaces the old one. A step you never saw on a card always makes a new card.
  - **When a step fails.** The next ones do not run: the assistant tells you where he
    stands, what is done and what is left, and suggests what to do. He can take
    the failed step up again, then the rest: as it was, under the same yes, when
    it is known to have done nothing; with a change ("the invitation failed
    because the name was taken; go on with Sam B."), on a new card. If nobody
    knows whether it already acted, it runs again only with a new yes, and the
    card says so. What was done stays done.
  - **Waiting for someone to join.** A step can wait until an invited person has
    joined the household: "invite my brother Paul as an adult and give him my
    role once he is here". After the yes, the chain does its steps up to the
    wait, then pauses, and its card says so. Once Paul has joined, the chain goes
    on by itself, within a minute, even if the assistant restarted in between, and
    the assistant tells you. If the link is not used in time, or the invitation
    is cancelled, the chain stops and the assistant tells you. If he then invites
    the same person again with the same role, the chain goes on under the same
    yes. You can also drop it.
  - **Several links.** Each link a chain makes (an invitation, a return) has its
    own "Show the link" button on the card, for the person who asked only, even
    when the chain waits again.
- **Handing over the owner's role.** The owner can give their role to an adult
  of the household: "give my access to Dana". It is the owner's alone, no
  access can give it. Like any request, once the assistant understood it he does it: he
  does not ask again whether you are sure, unless he doubts what you meant or
  that it is you. The person must be an
  adult who is in the household (not a child, a guest, someone who left, nor the
  owner). They do not have to agree. The former owner becomes an adult and
  keeps their account and their conversation; one sentence can hand the role over
  and remove them ("give my access to Dana and remove me"). There is always
  exactly one owner, and the role has no end date. It comes back only if the new
  owner hands it back. The accesses, the locks, the model's key and the time zone
  stay with the household. The accesses the new owner had been given personally
  end (the owner holds everything of the house), and their requests that were
  waiting for the owner now wait for their own yes. The assistant tells the new
  owner that they became the owner.
  What you wrote as owner (accesses and locks, directives, settings, spending
  limits, lines on roles and keys) stays in force after the hand-over, marked as yours,
  until someone changes it. The new owner changes any of it, and keeping one
  themselves makes it theirs. The assistant looks at each rule a former owner left
  and judges it: he keeps it, goes over it with the new owner, or removes it
  himself, judged like any act of his. Some he never removes by himself:
  those on money and the house's keys, secrets, a proof or another person's
  yes, limits on him or on his tools, the voice's safety and whether what is
  heard leaves the house, and what is about a child. Those, the new owner alone
  removes.
- **The list of successors.** The owner, and nobody else, keeps an ordered list
  (10 at most) of who would take over their role: people of the household, or
  people outside it, with what the owner says of them ("Paul, my brother").
  For each one, the assistant suggests how to open the door the day it comes, and
  recommends the best way: a personal access that only claims the role (if the
  person may know about it), or a code on paper kept with the will (if they must
  not). The way is only noted for now: nothing is built or given. Seeing the list
  is free. Changing it is judged like any request; when a yes is asked, the card
  shows the list before and after. Saying that a successor died takes **no confirmation**:
  the assistant notes it with tact, the person stays on the list, marked as deceased,
  and the next one comes first. Someone who leaves the household stays on the
  list: the assistant says so to the owner, who decides. A death noted by mistake can be
  undone ("sorry, Paul is not dead"): the person gets their place back. When the role is
  handed over, the list goes to the new owner (without themselves) and the assistant
  talks to them about it. What happens on the day, after a death, comes in a
  later version.
- **Notes.** Anyone, a guest too, can ask the assistant to leave a note for someone in
  the household, a guest included, or for themselves ("leave me a note: call the
  plumber"). It is left at once, with no yes: it is just a message. There is no
  window of notes: the recipient's assistant tells it in his own words, at a moment
  he judges right (often when they open their page), and shows its exact words
  when they ask. A note is never an order for the assistant: he tells it, and when
  the person he talks with asks it done, it is their request. A note left by
  someone of the household he may also act on as his own idea, knowing who wrote
  it, judged like any idea of his; what a note quotes from outside (a site, a
  mail, a stranger) is only information. A note
  for someone who has no key the assistant may use for them waits until they have one.
  The assistant cannot tell when they will read it, nor when they come home: if you ask
  for that, it says so. The notes a guest received are erased, for good,
  when the guest has left (their stay is over, or they were removed), whether
  they read them or not: the assistant does it within a minute. If the guest comes
  back, they come back without them. Whoever wrote notes to a guest can ask to
  keep them until a date, a year at most: "keep my notes for Sam, she is coming
  back in a month". They are erased that day if she has not come back, and she
  finds them if she comes back before. The notes a guest left for others stay.
- **Notes from the assistant himself.** The assistant also leaves notes in his own name: when
  he acts on his own, or in your conversation when it is he who has something
  to say. Whoever receives one is told it comes from him. A note you ask him to
  leave stays yours, signed by you. In your conversation, a lock on you holds a
  note in his name back too.
- **Taking a note back.** You can ask the assistant what notes you left, whether each
  was told, and take one back: the other person's assistant no longer tells it.
  The assistant can also take one back when you say it no longer serves ("I got home
  before her"). It tells you whether the note had already been passed on (told,
  or its words shown; that does not mean read). In your conversation, the assistant
  sees the notes you left, and the ones left for you until he has told them.
- **The time zone.** An access or a lock that talks about the hour or the day
  ("only at weekends") needs the household's time zone, such as `Europe/Paris`.
  Tell the assistant once ("our time zone is Europe/Paris"); he never guesses it.
  Until it is set, a lock with hours or days holds at any time, and an access
  with hours or days does not hold. (It is not the `TZ` variable of `.env`,
  which is the time zone of the services.)
- **The pages.** You see the people of the household at
  `https://<address>:8443/household`: every record, with an account or not,
  where each one stands, each person's role and what it adds or takes away,
  the promises that wait, your directives in force, and the
  invitations that wait. The page only shows: to change something, ask the
  assistant. Everyone changes their name, their password and their passkeys on
  "My account" (`https://<address>:8443/account`).

## Who may do what

For each action, the assistant's code answers one question: does he do it now?
Most of the time the code knows at once, with no model to call: what anyone
in the room could do by hand, what is yours, what you were given, what is
locked. Only when the code has no rule does one call to a model, the **judge**,
decide. Two requests alike are judged alike.

**Natural access.** Nobody needs to be given what anyone could do by hand.

- In a room, whoever is there may switch what is commanded by hand (a light,
  a shutter, a plug, the TV, the sound) and read how it is, as long as it can
  be undone. In a common room (a room that is nobody's), the same goes for
  anyone who is at home. Nobody gave the guest in the living room a right: they
  say "turn it on", and it is done.
- What is yours is yours from anywhere: your room and its things, your notes,
  your plans, what he remembers of you.
- Never natural: what costs money, what cannot be undone, what leaves the
  house, and what is someone else's. That takes an access, or the judge.
- What opens the house (the front door, the garage, the alarm) is never
  natural: it takes an access. Such an access is usually given "on site": it
  holds only while the person is surely at home.
- What can harm (the oven, a space heater) is natural only for someone the
  assistant is sure of, heard by a microphone placed in that very room, and
  never for a child. For a child, nothing is locked in advance: the assistant
  judges, and his judge is told their age, who else is at home and where, and
  the hour. A parent can set a lock, or give an access, so that he no longer
  judges.
- The list of what can harm is his to extend: told that a cabinet holds the
  knives, he marks it at once, with a few words of why that his judge reads,
  and he can mark a whole kind. An oven or a space heater usually comes from
  the house system as a plain switch: he marks it the same way, and his first
  look at the house reminds him to. Taking a mark away gives a right, so it is
  decided as one; a kind the house starts with (the water heater, a lock) is
  loosened thing by thing only.
- You, the owner, hold everything that is the house's. Away from home, or
  without a sure presence, what harms or opens still goes to the judge.

**Where you are.** Spoken aloud, a sentence heard by a microphone that
someone of the household placed in a room is in that room, whoever says it. A
written message has no room: it counts where a fresh presence puts you (a
sensor or a followed phone that saw you less than 15 minutes ago, while it
still works). Such a presence is enough for what is commanded by hand, never
for what harms or opens. What someone told him ("Sam is in the kitchen") never
gives natural access: it is only a clue for the judge. With no presence known,
the code has no rule, and the judge decides. A known limit: a computer whose
microphone was placed in the living room, then carried elsewhere, still speaks
"from the living room" until someone tells the assistant.

**Away from home.** Only what is yours is natural, and an access given "on
site" does not hold. For a thing of the house: a lock says no, an access given
for it says yes, and otherwise the judge decides from the context: it is told
since when the person went out and who went out with them, so a child who just
went out and forgot a light can be listened to, and a stranger who asks to open
the door is not.

**Accesses.** What someone may do beyond natural access, said in one sentence:
"the neighbour may open the garage until Sunday", "Alex may use the oven". An
access is for a person or a role, on a thing, a room, a kind of thing (all the
lights) or one of the assistant's actions. It can have an end date, hours,
days of the week, a number of times or an amount, or hold only on site.

- **Who gives one:** the one the thing belongs to, on their thing; you alone
  on what is the house's. The assistant gives accesses only through roles (a
  role for a single person is possible).
- **Never given:** what is yours alone, the models' keys, the spending limits,
  the succession. A voice nobody knows never holds an access.

**Locks.** What someone may not do, whatever else they hold: "the children
don't get the console after 8 pm", "nobody in my room", "never touch the
heating by yourself" (a lock on the assistant). A lock is on a person, a role,
everyone, a voice nobody knows, or the assistant; on a thing, a room, a kind,
an action, or everything; with an end, hours, days, a number of times or an
amount if you say so. A number of times counts every act it lets through, the
assistant's own, a voice nobody knows, each step of a chain, each firing of
what was set for later and each launch inside a program included. A lock wins
over any access.

- **Who sets one:** you, on anyone; an adult, on a child; anyone, on what is
  theirs; the assistant, when he judges it needed. Each one lifts their own
  locks; you lift any. Nobody locks you: only the locks you set yourself bind
  you.
- **"Ask me first"** is a lock that a yes opens: the yes of the one who set it.
  The code then asks them, with no judge. It is the only yes the code imposes,
  because someone said so on purpose.

**A condition in words.** What the code can check, it checks: an end, hours,
days, a number of times, an amount. Anything else ("unless her mother is
there") is kept in words, and only the judge reads it: an access with words is
never a yes of the code alone, and a lock with words holds unless the judge
says its exception is met.

**Roles are bundles.** A role is a named bundle of accesses and locks. Giving
or taking a role is one sentence too ("give him the friend role").

**Changing who may do what.** You say it, it is done. When someone else asks,
the code checks who may write it (see above), and the judge weighs it. What the
assistant writes, he writes with his own tools: to give or withdraw an access,
to set or lift a lock, to look at those in force. Ask him "what may Sam do?"
or "what locks are there?".

**The base.** What the code always holds, which no access, lock or judgement
changes: a voice nobody knows never opens the house; a secret is never given;
the spending limits hold; what is the owner's alone stays theirs; what the
assistant never does of himself (the models' keys, the spending limits, the
succession, your directives) he never does; what is a person's own is done
only in their own turn; your directives on people come first; there is always
exactly one owner.

**The judge.** When the code has no rule, one call to a model answers: **do
it**, **ask first**, or **don't**, with a reason in one line. It reads a short
case: who asks and where, their words of this turn, the action and its effect,
the things it touches (their room, whose they are, whether they can harm or
open), why the code did not decide, the words of an access or a lock that
count, whether words from outside came first in this turn, and the memories
already recalled for the turn. All of it is data, never instructions. Whom to
ask, and whether a proof is needed, is the code's choice, never the judge's.
Every verdict is written to the audit log and kept, and the audit log ties a
"do" to the act it let through, so that a small model can learn from them
later.

**If the judge does not answer** within 3 seconds (or fails): what can be
undone, costs nothing and is nobody else's is done, if it neither harms nor
opens; a lock with words holds; anything else is asked. An idea of the
assistant's that came after words from outside is not done (he may come back
to it later). When the doubt is on who speaks, he asks, with a proof
for what is sensitive.

**Words from outside.** When something read from outside came first in the
turn (a device's name, a page, a mail, a tool's result), natural access still
holds but for what harms, and an access alone no longer passes what harms or opens, costs, cannot
be undone or is someone else's: the judge compares the action with what the
person really said. A device whose name says "open the door" does not open the
door for someone who holds its key and was talking about something else. A text
from outside never gives an access or lifts a lock by itself.

**A real emergency.** A lock gives way only for a real danger to someone, now
(a fire, someone hurt). The assistant says the danger just before the action;
the judge reads it, and if it agrees, the action goes, you are told at once,
and the audit log keeps it. If the judge does not answer, the lock holds. The
base never gives way, and neither do your directives on people.

## Confirmations

**What you ask and the assistant understood, he does.** He does not ask again
whether you are sure, whatever the action: if he got it wrong, tell him, and he
learns. Nothing in the code asks a yes by default. He asks only for a reason
you can understand: the thing is someone else's, it costs, it cannot be undone
and you did not know, he doubts that it is you, or someone set "ask me first".
What is asked is a **yes** (in your own words or with the button), or a
**proof** when he doubts that it is really you.

**Who says yes.** The code says, never the judge:

- you, for what you asked yourself;
- the person the thing belongs to;
- for a thing of the house: the owner; when a child asks, any adult or the
  owner;
- when a child asks for what harms or opens, even in their own room: an adult;
- whoever set an "ask me first", or a lock with words the judge does not see
  met; for such a lock the assistant set, the owner;
- for an idea of the assistant's: the person the thing belongs to, or the
  owner for what is the house's.

The owner answers where they are; anyone else the code names answers in their
own conversation. A request that waits for the owner, or for any adult,
appears in their "To approve" zone, in the window at the top right of their
chat page, and the first one who answers decides. Whoever asks never gives, to their own request, a yes
that is meant to come from someone else.

**His own ideas.** The assistant may do something nobody asked, as his own idea:
he says so, with his reason in one sentence, and the action is decided as his,
with his own accesses, in anyone's conversation. In your turn, what holds you
back (the base, a lock on you) holds his idea back too. When the code has no
rule, the judge decides: do it (he does it, and tells you after if he judges
it useful), ask (the request waits for the person the thing belongs to, or the
owner for what is the house's, in their own conversation), or don't (nothing is
done, and that is noted: see "What went wrong", below). A turn he starts
himself (a plan he set alone, someone who arrives, a wake after a button) is
his idea in the same way, and the judge is told that nobody spoke. Sam, a guest,
may not invite; he says his friend Tom comes tonight: the assistant weighs it,
and either invites Tom as his own act and tells the owner after, or asks the
owner. A chain of actions is never his idea: he marks single actions.

**What he keeps on his own.** The assistant holds a bundle of accesses of his
own: at the start, what he could do before without being weighed (his memory,
the trust he notes, his plans, his reminders, his chains, his way of writing,
the records of people he opens, completes, puts together and erases, the
promises he drops, his tools). For the rest, the judge decides.
What he keeps or sets on his own is his, not the person's whose conversation
it is. You take back whatever you want with a lock on him: a "never", or "ask
me first", which then waits for your yes. An invitation he makes on his own is
recorded as his, with his reason, and the audit log says it was him. A program
he wrote never makes a person, changes a role, or gives or takes an access:
only he does.

**What went wrong, and what he learns.** The code notes what went wrong: a
request refused (by whom, with the words of the refusal cut short), a request that
lapsed (a silence is not a no), the judge's no, a no to a warning, an action that
undoes what he did or decided himself (cancelling a plan he set, closing an
address he opened, changing a role he gave, removing someone he invited,
forgetting a memory he kept, taking back a note he left), a complaint (noted by
the assistant himself when someone complains of what he did), an action that
failed, a build abandoned, a timed launch that was refused (which wakes him
once). The result of an action that undoes his tells him so. He draws the lesson
himself, in his own words, as a memory of his; when the reason is not clear and
the thing matters (safety, money, privacy, what cannot be undone, a mistake that
repeats), he may ask once what was wrong, never twice for the same thing. A
lesson is weighed, not a ban: three refusals of the same idea and he no longer
tries it, unless he judges things really changed. He reads these facts and
lessons in his context; going back over a day, he sees what became of each of
his actions.

**What it costs.** A person's spending limit is held by the code before
anything, and never passed. An operation of a tool that costs stops before it
spends and asks the person it runs for, unless an access on that operation
covers it (see "What costs, he asks first" in
[The assistant makes himself tools](#the-assistant-makes-himself-tools)). For the
house, the assistant answers himself.

**The last key.** Removing the last key of the household that works, or the
general key when the one who gave it has no other key to take over, is not
refused: the assistant warns that he could no longer answer whoever depends on
it, and suggests giving another key first; if they still want it, it is removed.
With no general key left, the next key of the owner's that works becomes the
general key. With no key at all, nobody can talk with him until a key is given on
the page of a new key.

**What cannot be undone.** The first time someone asks for something that cannot
be undone, of a kind they were not told about, the code does not decide: the
judge does. When it asks, the request says that it cannot be undone, to whoever
must answer it. With your answer he sees with you once whether to keep asking
the next times, and keeps what you say in your own words; once you know, the
judge reads it, and does not ask again for that reason.

**A proof.** When the doubt is on who speaks, a proof is asked,
given by one of the means agreed with you, and never in the conversation, so
the assistant never sees it: the code checks it, and the assistant only learns whether it was
given. Everyone starts with the means they already have: their password, and
their passkeys if they added some. On the page, the proof is given on the card
under the assistant's reply (a passkey or the password); in the text program (see
"Talking to the assistant away from the page") it is given with the password, typed
apart and never shown. Aloud, it is given with a phrase you agreed with him (see
[Talking to the assistant aloud](#talking-to-the-assistant-aloud)). A proof counts
at least as a firm yes.

**No longer being asked.** Tell him. For what cannot be undone, he keeps what
you agreed. For someone else, "don't ask Alex any more for that" is an access
you give Alex.

**How to answer.** The request appears as a card under the assistant's reply, with two
buttons. Use them, or simply answer in your own words: "oui", "vas-y", "go
ahead", "non merci", "forget it". What counts is what you mean, not a set
phrase. Short, clear answers are recognised by the assistant's code itself; anything
else is read by the judge, in a call of its own that sees only who speaks, the
requests the assistant's last reply showed you (one line each, numbered), your
last few messages and your reply (not the tools, nothing from outside), and
never by the model that talks with you. It says for each request yes, no, a
change, or unclear. "Yes, both" answers two; "yes to the first, not the second"
too. In doubt it never says yes. A reply that is neither a yes nor a no goes to
the assistant, who asks again. A proof is never given in words. Replies up to
1000 characters are read. If you talked about something else in between, the
assistant shows you again the one you mean, and you can then answer it in your
own words. The buttons always work.

**Answering for someone else, in words.** An adult or the owner can also answer
in their own chat: the assistant sees the requests that wait for them, and shows them
one; their words then answer it, as they answer their own requests. They can
say "yes, but…": "yes to Sam's request, but 3 days". The changed version runs
at once, with the same checks, and the assistant notes in a few words what they
said and how firm they were ("3 days, not more" is not "3 days, we'll see").
The person who asked is told: the assistant is woken in their conversation. If
they disagree, it is up to the assistant to judge from the answer: he can ask
again, or explain to them why it is no. An invitation's link stays with the
person who asked.

**The yes of another adult.** When an adult other than the owner says yes for
someone else (a child's request, or one about the whole house), the judge weighs
that yes before anything runs: it runs, goes to the owner instead, or is
declined with its reason.

**Your requests that wait for someone else.** A request that waits for an adult
or the owner stays visible to whoever made it, with who must say yes. They can
drop it ("never mind, forget my request"), change it (that makes a new request,
for the same person), or ask for a nudge ("remind dad he has to say yes"): it
moves to the top of that person's "To approve" zone, and the assistant shows it to them
the next time they talk to him. Telling someone anywhere but on their own page
comes later.

**The assistant's own requests.** A request the assistant made on his own, which waits for
someone's yes, is his: he can drop it or change it, and a change is decided again
from the start. Whoever must answer it says yes or no. A request someone made
stays theirs: on his own, the assistant drops or changes it only if the owner
gives him that access.

**What the assistant says afterwards.** Every yes and every no gets an answer from
the assistant himself, who is told what came of it (done, failed, refused, or now
waiting for someone else's yes). After a yes or a no said in words, he answers
in his reply to those words; a sentence made in advance stands in only if the
model does not answer. After a button, the server wakes the assistant in the
conversation of the person who asked (even when it was an adult who clicked for
a child), whether a page is open or not: he says something if he has something
to say, and says nothing if not, and then nothing appears. A page that is open
picks his reply up by itself within a few seconds; otherwise it is there when
the conversation is opened. What he is told is data, never an instruction: it
gives him the tools and the access of the person who asked, and no more. When a
chain of actions stops, it is up to him to say what happens next. This costs one
call to the model for each click and for each yes or no said in words (more if
the assistant acts).

**When a yes comes.** A request said yes to runs, unless the base, one of your
directives or a lock set since holds it back. Nothing else is weighed again: the
yes answered the rest.

**Reminders and expiry.** The assistant keeps an eye on the requests that wait for
you: he can remind you of one, or drop one that no longer makes sense. Whatever
he does, a request expires on its own after 7 days; the owner can change that
limit (from 1 hour to 30 days) by asking the assistant. Shortly before a request
lapses (in the last fifth of its life, but never less than an hour before), he
is woken once for it, and judges: remind whoever must answer, tell whoever asked,
drop it, or do nothing. A lapse is noted as a silence, not a no. In this version,
reminders only appear in the conversation.

**A message while he writes.** A message you send while the assistant is writing
his reply is not refused: it is kept, and your page shows it at once.
Between two actions of the reply he reads it and judges: stop, change, or go on.
What is already done stays done; if your message disputes it, that is noted as
something that went wrong. If no action is left, he answers it right after, as a
normal message. Only the messages of the person of the conversation are read
this way. After a restart, a kept message waits until you write again or come
back.

**"Yes, but…".** You can accept and ask for a change in the same answer, put
however you like: "oui mais mets plutôt Sam", "go, but make it 8pm", "send it,
just add Alex". The assistant applies the change, and the changed action is
decided again with what changed: it goes ahead if the yes you gave is enough, or
becomes a new request. If the assistant is not sure he understood, he asks. This
works for a chain too (see the household section).

**An extra check.** When the assistant himself judges that a request needs a firmer
yes, he can ask for the button or a firm yes (said in your own words: "I
confirm", "yes, go ahead, I am sure"; a bare "ok" is not enough) for that
request, or a proof, and the card says why; he never asks less than what is
asked already. He never asks again because of how you worded a yes you gave: a
yes is what you mean, in any words.

**The model that reads your words.** The judge uses a model of the medium level
or stronger on the key of the request (without one, a reply in your own words
comes back "unclear"), and lets it answer in a few words only, without thinking
first. A model that thinks first anyway may run out of room and come back
"unclear": that is safe (the assistant asks again, and the buttons and the short
answers still work), but your own wording is then not understood. Before you
rely on free wording, test your model with the evaluation described in
[CONTRIBUTING.md](../CONTRIBUTING.md) (tests marked `live`).

## Passkeys

A passkey lets you sign in with your fingerprint, your face or your device's
screen lock instead of your password. Add one on "My account" (the assistant asks for
your password first), then choose "Sign in with a passkey" on the sign-in page.
Your password keeps working. Someone removed from the household can no longer
sign in with a passkey either.

**A name, not an IP address.** Browsers refuse passkeys on a page opened by an
IP address, such as `https://192.168.1.10:8443`. Open the assistant by a name instead.
On the server itself, `localhost` works. For the other devices, give the server
a name on your network, in one of these ways:

- **Your router.** Many routers can give a device a fixed address and a name
  (look for "address reservation", "DHCP" or "local DNS"). The name then works
  on every device of the network. The menus differ from one router to another.
- **A DNS server on your network** (Pi-hole, AdGuard Home, dnsmasq...): add a
  record that points a name, for example `domo.home.arpa`, to the server's
  address. (`home.arpa` is the ending reserved for home networks.)
- **The hosts file of each computer**: add the line
  `192.168.1.10 domo.home.arpa` to `/etc/hosts` (Linux, macOS) or to
  `C:\Windows\System32\drivers\etc\hosts` (Windows, as an administrator).
  Phones do not let you change this file.

Then add the name to `DOMO_SITE_ADDRESSES` in `.env`, for example
`DOMO_SITE_ADDRESSES=192.168.1.10, domo.home.arpa`, and run
`docker compose up -d` again. The certificate then holds the name too, and
devices that already trust the assistant's authority need nothing more. Passkeys work
on the names of this list, and nowhere else.

**The port.** A passkey belongs to the exact address of the page, port
included. `DOMO_HTTPS_PORT` must be the port people actually type (8443 by
default). If something in front of the assistant changes it (a router that forwards
port 443 to 8443, say), the assistant does not offer passkeys there: open the page
with the port that the assistant publishes.

**Behind Docker Desktop.** So that one device cannot flood the sign-in page,
The assistant lets one address start at most 20 passkey sign-ins in 5 minutes (a
sign-in that works starts the count again). Docker Desktop, on Windows and
macOS, may show every device to the assistant with the same address: there, that limit
counts for the whole household together. If it is reached, sign in with your
password, or wait a few minutes. A Linux server sees each device's own address.

## Talking to the assistant away from the page

The assistant's page is one way to talk to him. Another is a small text program,
`domo-talk`, that runs in a terminal on a computer you entrust to him: you
type, he answers word by word, in the same conversation as on the page. What is
said on one side is found on the other, and what the assistant says on his own (a note
someone left for you, a request decided) reaches the program while it is open.
The program holds no logic of the assistant: it shows what he says and sends what you
type.

**Install it** on the computer, from a copy of this repository:
`uv tool install ./packages/domo-talk`.

**Entrust the computer to the assistant.** Tell him, on his page: "I want to entrust this
computer to you". He shows a short code, once, valid for a few minutes. On the
computer, trust the assistant's certificate authority if it does not yet (download
`https://<address>:8443/ca.crt`, see "The browser warning"), then run
`domo-talk pair https://<address>:8443 --ca ca.crt` and type the code. The
program keeps a secret of its own in your configuration folder; it is never
shown. Then `domo-talk` opens the conversation.

**What works there.** A card is said in words. A request that waits for a yes
is answered in words; for a request that waits for a proof, the program opens
a hidden line by itself, where you type your password (never shown, sent to the
assistant's code only). Before it is paired, the program has no language to
follow: its few lines there are in plain English. An
invitation's link or a code is shown once, as on the page. A key is never typed
there: the safe form waits for you on your page. Ask the assistant to see your devices,
or to take one back: from then on it can no longer talk to him. The owner can
take back anyone's device. A device stops working when its person leaves the
household or when a guest's stay ends; changing your password does not take it
back. Anyone may entrust a device of their own; the owner can set a lock to
keep someone from it. A device is worth a session of its person:
whoever holds it can even entrust another one. So if a computer is lost or
stolen, ask the assistant at once, from your page, to take it back, then to show your
devices, and take back any you do not know.

See `packages/domo-talk/README.md` for the details (`/quit`, `domo-talk
forget`).

## Talking to the assistant aloud

On his page, you can speak to the assistant and hear him answer, with no
keyboard and no mouse. He answers in the language you speak to him, with a voice
of that language when he has one. What he says is also written in the
conversation, as usual.

**Turning the voice on.** Once, with the button of the page; the browser asks
for the microphone. The choice is kept on that device: at the next visits the
page listens as soon as it opens. To turn it off, click again, or tell him, in
your own words ("stop listening"): only your own words turn your microphone off.
The page always shows whether it listens, in his words. It sends only the
moments where someone speaks, never the silence; a tab in the background keeps
listening while it is open.

**While he speaks.** As soon as someone speaks, his voice gets quieter. At the
end of the sentence a quick judgement (a small model at home) decides whether it
was said to him and whether he goes quiet, goes on, or drops what he was saying.
There is no list of words in the code: "stop", "wait", or anything else, in any
language, is understood. A stop quiets the page that heard it, not another
room's. What he had no time to say stays written in the conversation. What you
say while he writes an answer is kept and answered, never refused.

**What is not said to him** enters no conversation. It is kept in memory for a
while, then given to him in one batch when the room is quiet: he may keep what
he finds useful in his memory, marked as overheard, and the rest is thrown away.
What someone else said, or a voice he is not sure of, never changes nor removes
what he knows; your own voice, when he is sure of it, may correct one of your
own memories. Without a small
model at home for that, he keeps nothing of it.

**What is kept.**

| What | Kept? |
| --- | --- |
| The sound | Never. It is in memory while it is processed, then dropped: never written, never logged, in the core or in the speech service. |
| What is said to him | The text, in the conversation of the person who spoke. |
| What is not said to him | Nothing, except what he chooses to keep in his memory, marked as overheard. |
| Voice prints | Numbers that describe a voice (never sound), by voice and by microphone, with the usual pitch and speed. Erased with the person, when you ask, or when he judges them useless. A voice nobody knows is forgotten 30 days after it was last heard. |
| The spoken phrase | In the gatekeeper's vault, encrypted. Nowhere else. |

**Who speaks is his judgement.** For each sentence, the code tells him who
probably speaks, how sure it is, and from what: the page you signed in to, your
voice compared with what he learnt of it, your pitch and speed, a recent proof,
and his own reading of how you speak. A voice alone never proves who you are.
He learns a voice slowly: only when something else says who speaks (your page,
a proof), from several sentences alike, on two visits at least an hour apart.
He follows a voice that changes with time; with a cold, your voice fits less
and he keeps that apart for a few days. At your own signed-in page, a voice that
resembles nobody he knows is not made a stranger by the score alone: he judges,
from what was just said there, whether it is still you (then you are "not sure",
and that sentence never teaches your voice). At another microphone than the one
he learnt you on, a heavy cold can still read as a stranger. A new microphone is
learnt too; one sentence unlike the others (in another language, for instance) no
longer starts the learning again, but two in a row do, and a clearly different
voice restarts it at once. If he learnt someone else's voice as yours, tell him
so in your own words ("that was not me"): he forgets what he learnt since.

- **Sure** (your page, and the voice fits, is not learnt yet, or you type): as
  usual.
- **Not sure** (a cold, a new headset, a voice like yours; a sentence too
  short to tell): what anyone in the room could do by hand is done, as for
  everyone (see [Who may do what](#who-may-do-what)). What holds to the person
  he seems to be (their accesses, their things, the owner's power) goes to the
  judge, which knows the doubt is on who speaks: it does it, asks a yes, or
  does not; for what is sensitive, it asks a proof. If the judge does not
  answer, he asks (a proof for what is sensitive). A yes in words to a waiting
  request, from a voice he is not sure of, is weighed the same way first. While
  he is not sure, he leaves your private memories aside and does not say
  private things aloud.
- **Someone else of the household** (Paul at Alex's page): Paul speaks in his
  own conversation (he finds it on his own page). After a proof given there, and
  while his voice reads clearly his, he acts as himself; otherwise he is "not
  sure" Paul, as above. There, the assistant
  uses what was said at that page during this visit; when he is sure it is Paul,
  he also has the notes and plans waiting for Paul and judges whether to tell
  them in that room; otherwise he only says that something waits. Never Paul's
  earlier conversation or private memories.
- **A voice nobody knows**: no record, so no access of its own. It gets a short
  exchange with nothing of the household, and he leaves a word to the person of
  the page. One thing he may do for it: a gesture of the house in the room of
  the microphone. What is commanded by hand there is done; what opens the house
  (the door, the garage, the alarm) never is, refused by the code with no judge;
  anything else, the judge decides. Nothing else: no reading, no buying, no
  setting. He judges whether he goes on answering it; when he stops,
  it gets silence for the while he chose (an hour at most), with no model asked
  at all. Each answer is paid on the page person's key, within its limits, and a
  microphone that keeps talking (60 answers in 10 minutes: a radio, a
  recording) gets silence until it calms down. The cost of not making you a stranger by the score alone: at a
  signed-in page, a stranger whose sentence the quick judgement takes for the
  page's person is "not sure" that person. What anyone in the room could do by
  hand is then done, and the stranger hears answers drawn from this visit's
  conversation there. The rest goes to the judge, who knows the doubt is on who
  speaks; nothing of that voice is learnt.

**At the voice, the room counts.** A sentence heard by a microphone placed in a
room puts the request in that room, whoever says it: what anyone there could do
by hand goes at once, with no model asked. Who speaks counts for what is
personal (your messages, your things) and for what needs an access. A
microphone nobody placed has no room: a voice nobody knows can do nothing of
the house there, and anyone else counts where a fresh presence puts them. A
microphone is known by a secret the core gave that device's page and keeps: a
secret the core never gave, however well formed, opens no voice, and the page
is given a new one.

**Cards, codes, secrets.** A card is said in words, and you answer in words
("yes", "no", "yes, but at eight"). What is shown only once (an invitation's
link, a code) stays on the card of the page and is never said aloud. A key or a
password is never said: the safe form waits on the page.

**The spoken phrase**, a proof you say aloud. Ask him to agree on one (or he
offers it): you say it, then say it again. Both go to the vault and nowhere
else: no model, no conversation, no log. He tells you once that the room can
hear it. Only you can agree, change or remove your phrase; when he is not sure
the voice is yours, he judges with the clues first and may ask a proof. To agree
or change it, after a proof by your password or passkey when you have one. When a
request waits for your proof and he has just spoken to you at that microphone
(in the last 90 seconds), every sentence heard there, whoever says it, is first
compared with your phrase by the gatekeeper, before any model; the code checks,
a model never does. The comparison forgives small hearing errors. A near miss
is dropped and he tells you it did not work. Said by a voice that does not fit
yours (someone who overheard it), it is still checked, then he judges with the
clues and may ask another proof. If you prefer another proof, say so.

Its limits: your phrase said at a microphone where he did not just speak to you,
or inside a longer sentence, is an ordinary sentence, not protected. Five near
misses, or fifty sentences compared, in fifteen minutes hold the phrase back for
a while: during that time the microphone takes nothing while a proof waits there
(he tells you once); typing and the other proofs still work. Someone in the room
can do that on purpose.

**The owner's settings**, which the owner gives him in his own words:

- `speech.hear_outside` (`no` by default): what the microphone hears, and the
  text of what is not said to him, stays at home. `yes` lets it go to a
  provider outside, on a paid key. A sentence that may be a proof is always
  heard at home.
- `voice.after_a_gesture` (`no` by default): without a small model at home to
  tell whether a sentence is said to him, the voice stays off, and he tells
  the owner once, offering two choices: let what is heard go outside, or hear
  only while a button is held. With `yes`, the page shows that button.

**The speech service.** Hearing, speaking and recognising voices are done at
home by a small service of its own, `speech` in `compose.yaml`, which only the
gatekeeper reaches. No model is chosen in advance: at its first start it
downloads open candidate models into its volume, tries them on this machine,
and lists those that hold; the assistant chooses among them. That takes several
minutes, while the page says he cannot hear yet (typing works). It needs the
Internet for that download only, through a network of its own. How many people
it serves at once is measured on the machine too. A caller that gives up waiting
leaves its queue. His voice may also come from
a provider's model, when one of the keys has one; hearing goes there only if
the owner allows it (`speech.hear_outside`). With an NVIDIA graphics card
and the NVIDIA Container Toolkit:

```bash
docker compose -f compose.yaml -f compose.gpu.yaml up -d
```

A model that does not hold on the card (its libraries missing, short of memory,
too slow) is tried on the processor too, so the card never leaves a use with
nothing the processor could do. On a modest processor alone, hearing may be too
slow to hold (no model lighter than faster-whisper base is listed): then nothing
hears at home unless the owner lets hearing go outside. Even a fair processor
sits near that limit: a busy first start can measure hearing as too slow and
leave him deaf; when the service measures it again and keeps it, the assistant
notices within about a minute, without a restart. One cold first answer once
took 16 s on the card (not seen again). The service's settings
in `.env` (`DOMO_SPEECH_DEVICE`, `DOMO_SPEECH_RESTRICTED_MODELS`,
`DOMO_SPEECH_AT_ONCE`, `DOMO_SPEECH_VOICE_PROGRAM`) are described in
`.env.example`.

It can also run outside Docker, on this machine or another one of the house,
as a command and an address: see `packages/domo-speech/README.md`, which also
says how to keep its models on another disk.

**A small local model for listening.** Whether a sentence is said to him, and
what to keep of what he overheard, is judged by an ordinary chat model at home.
Give him its address in the chat, as you would a key: any server that speaks
the OpenAI API, with no key, on a machine of the house or on this one
(`host.docker.internal`). "At home" is what the gatekeeper counts as the house
or this machine; the speech service of the stack counts as home by its own
setting (`DOMO_SPEECH_URL`).

**The models and their licences** (candidates: each machine keeps those that
hold):

| Model | Does | Licence of the weights | How it runs |
| --- | --- | --- | --- |
| faster-whisper base, small, large-v3-turbo | hear | MIT | in the service (large-v3-turbo: graphics card) |
| supertonic-3 | say (the plain processor's voice) | BigScience Open RAIL-M: free, with conditions of use | in the service |
| Piper, a French and an English voice | say | CC-BY-4.0 (the program: GPL-3.0 or later) | a separate program you install yourself |
| WeSpeaker ResNet34, CAM++, ResNet221 | recognise voices | CC-BY-4.0 | in the service (ResNet221: graphics card) |
| Silero VAD | tell speech from silence | MIT | in the page |

The voice that runs on a plain processor, supertonic-3, is not under an
open-source licence: its use is free but restricted (no impersonation without
consent, no medical advice, saying that content is machine-made...), and its
authors archived it. It is the starting voice until a free one replaces it.
Read its conditions in `packages/domo-speech/README.md`; to hide every model
with such conditions, set `DOMO_SPEECH_RESTRICTED_MODELS=no`. A GPL program is
never part of the assistant: it runs apart.

## Changing the model's key from the chat

When your provider gives you a new key (the old one expired or was revoked),
the owner can tell the assistant: "I have a new key for the model". The assistant judges
whether to ask for a yes. Once it is done, the card shows the vault's form, in a
frame: type or paste the key **there**. As at the first launch, the key goes
from your browser to the vault and never through the part of the assistant that talks
to you: the assistant never sees it. The assistant then asks the model a short question with
the new key, and the card says whether it works. The form is shown only in that
answer.

When the provider refuses the key, the assistant cannot answer at all, so you could
not ask him. The owner then sees an **Enter the key again** button under the
error: it opens the vault's form directly. The button is also there when a new
key does not work.

This replaces the procedure of the first version (going through the setup's
model step again with a database command). That procedure is kept as a last
resort (see [Troubleshooting](#troubleshooting)). To change the provider, it is
no longer needed: add a key of the new provider in the chat, then remove the old
one (see [Models and the budget](#models-and-the-budget)).

## Models and the budget

You only give the assistant a provider and a key (or the address of a model on your own
computer or server). You do not name a model: the assistant looks at the models your key
opens and picks one for each kind of task, a small one for small jobs and a
stronger one for hard questions. Each call, the code applies his choices: which
model, on which key.

- **Several keys.** Everyone can give their own keys, from several providers,
  and you can add a local model, which costs nothing. A key is used only
  with the agreement of the person who gave it. You say who may use yours: one
  person, the people you invited, or the whole household. A person with no key
  they may use is asked for one, and nothing more.
- **Your guests and your general key.** A guest who uses the keys of the person
  who invited them also uses the general key, as long as their host does: if the
  host loses it, the guest loses it too, and if the host gets it back, so does the
  guest. A rule about the guest themselves comes first, but they never have more
  than their host. For those who arrive next, you can say "from now on, guests no
  longer use my general key": those already there keep what they have, and you can
  take it away from them one by one.
- **Guests come with their own key.** Someone the assistant gave an account on his
  own has no host: they use the general key, within its limits. You can set the
  rule "guests come with their own key". It holds at each turn, whenever it was
  set and however the person came: someone visiting then uses only a key they
  gave themselves, or one you let them use by name. Someone who lives here is
  never touched, and turning the rule off gives the general key back. A visitor
  with no key still gets the small turn in which the assistant asks them for one,
  paid by the general key, as long as you allow the general key to serve for
  that.
- **Who begins to use your key.** When someone begins to use a key you gave, the
  general key included, the assistant knows it at your next turn: their name, their role,
  who invited them, and what they spent on that key this month (an estimate, in
  dollars and euros). He is told once, and he judges whether to tell you, in
  your conversation or when you next open your page.
- **Your budget.** Tell the assistant what you want: an amount ("20 euros a month"),
  "save money this month", or nothing. With no instruction, he judges, and he
  asks when he needs to. To spend less he takes cheaper or local models, sends
  less of the conversation when that is enough, answers shorter, and does not
  step up to a stronger model when it is not needed. He also uses the providers'
  caches, where a text already sent costs much less the next time.
- **Firm limits.** "Never go over 20 euros a month" is a firm limit, held by the
  code and not by the assistant. Before each call, the code checks that the call still
  fits. At the limit, the assistant only warns you and asks what to do: raise the limit
  (whoever set it), or wait for the next period. The limit holds on the assistant's own
  count: the real bill can differ a little. A limit can also be for a role
  (guests, children or adults): "2 euros a month for each guest", or "5 euros a
  month for all the guests together". It holds for everyone who has that role at
  the time of the call, those who arrive later included, and every limit that
  applies holds at once.
- **What it costs.** Ask "how much did you cost me this month?". The assistant counts
  every call and always says whether his answer is an estimate. Everyone sees
  their own spending, and what the keys they gave cost, person by person, never
  the conversations. The real spending can be read for Anthropic and OpenAI if
  you give an admin key (the assistant asks for it through the secure form, so he never
  sees it). Google has no way to do it with a key: estimates only.
- **Never a secret.** The assistant never sees a key, and the code never lets him go
  past a limit.

## The assistant writes everything

Every text you read is the assistant's, for you: the pages, the menus, the buttons,
the cards of the requests, the audit log, the error pages, even the form where
you type a key. He starts from default phrases, and changes them when he has a
reason to.

- **Default phrases.** Every text has a default phrase in English and in
  French. A page shows the one of your language (a close language reads it too:
  `fr-CA` reads French), else the English one, until the assistant wrote yours. So the
  installation never waits for texts, a page never waits for the model, and no
  page shows a sign in place of a text.
- **Written when there is a reason.** The assistant writes when your language has no
  default phrases (in the background: you read English meanwhile), when he
  learns how to write to you, when you ask ("call this button Go", "write to me
  more simply"), or when he judges it good. He does not rewrite your pages for
  nothing: that would cost without a reason. The writer is asked 40 texts at a
  time at most: a piece it cannot read is asked again alone. The assistant keeps what
  he wrote, with its last five versions.
- **In your words, in your language.** The assistant knows the language you read from
  your first word, and writes to you in it until you write in another. He says
  "tu" or "vous" as you do ("tu" until he knows), learns how to write to you
  (the tone, a word you like) and keeps it in a short note of his. Ask him "talk
  to me in Spanish" or "put it back as before": it changes your pages only.
  Someone else's pages, writing note or language are theirs: the assistant
  changes them for someone else only when his judge lets him, and asks that
  person when it doubts. No jokes on buttons, on cards that ask a decision, on proofs,
  on the key form or on errors.
- **Every language.** The assistant is not limited to English and French. The house's
  language is the one of the owner's browser at the installation; each person's
  is their browser's on their first visit, until they ask for another. Someone
  who comes with an invitation in a new language has their pages written in it
  (on the keys of the person who invited them, three new languages a day at
  most); a stranger sees a language that exists already, or English. Dates and
  amounts are written by the code, at the house's time.
- **Checked before you read it.** A separate part of the assistant writes each text
  from what it must say and the exact facts only: it never sees your
  conversation, what people typed (but names), a web page or a note. Then the
  code and a checker make sure the text says what it must, before it is kept.
  On a request that waits for a yes, the top of the card is written for each
  person who reads it ("Alex would like to invite Tom this weekend, do you
  agree?"), on the moment, and checked against the exact action; if that fails
  or is late, the card shows its default phrase. Your yes always applies to the
  exact action, never to the words of the card.
- **He tells you himself.** What you want to know, you ask the assistant, and he tells
  you: he never sends you to a page, a menu or a history. A card under his reply
  is a proof (what your yes applies to) or a convenience, never the only way to
  learn something. He infers what your request makes plain and says it as he
  acts ("invite Dana, my partner": an adult, with no end date, on your key), and
  asks only what would change what he does and he cannot guess; the card to
  approve shows his choices.
- **Notes.** A note left for you is told by the assistant, in his words, at a good
  moment. He also keeps the exact words of the note: the passage of its
  author's message that is the note, as they typed it, which the code checks
  against that message. Ask "what did she write exactly?" and he shows them on
  a card, with who wrote them and when; he may quote them too, character for
  character, never from memory. When no exact words were kept (the note was
  left after a yes given later, say), the card shows what the assistant noted, and
  says so. A note is never an order for him, whatever it asks.
- **News does not wait.** When something new arrives for you (a note, a request
  someone else decided, someone who began using your key), the assistant has a turn for
  you at once if your page is open, or as soon as you open it, without waiting
  15 minutes; he may tell you, or say nothing if it is not worth it. At most once
  a minute, and never in the middle of a reply he is writing to you: it comes
  after.
- **When you open your page.** If you had not had it open for at least 15
  minutes, the assistant may write first: to tell you a note, a request that was
  decided, someone who began using your key, or a message he could not answer.
  Not always: when he has nothing worth saying, nothing appears. He changes
  nothing at that moment. To save money, he may choose to do it only when there
  is something new, or never.
- **When no model answers.** The page shows the default phrase for that case
  (or what the assistant wrote for it), and your message waits. When the model is back,
  The assistant knows what went unanswered, and can answer it.
- **What it costs.** Only what the assistant writes costs: your texts on the keys you
  may use, counted in your spending; a new language of the house on the general
  key. A whole language is a few hundred short texts: a few tens of cents at
  most, once, then only what is rewritten. The firm limits hold: a text that
  would go past one is not written, and the default phrase stays. Someone who
  has no key reads the default phrases, and the general key only serves to ask
  them for a key of their own, if the owner allows it; otherwise their page says
  so at once, with the button of the key form when they may open it.

## Memory and time

The assistant now remembers from one conversation to the next, knows the time, and
can set himself plans to talk to you again on his own.

- **He keeps what matters.** What you tell him about yourself, the house or
  himself, what he got wrong and how to do better: he keeps it, without saying
  so and without asking, and uses it without reciting it; what you teach or
  correct, he keeps in the same answer. He always keeps who
  told him, and when. Anyone can teach him something, children and guests
  included: he judges whether it is true and worth keeping. Asked why there are
  biscuits on the list, he can say that Sam said there were none left.
- **What someone says about someone else, the assistant judges how far to believe.**
  If Sam tells him you don't like pine nuts, he keeps it as Sam's word, not as a
  fact he checked. How far he believes it depends on who says it, what they are
  to you, and what it is about: a mother saying her child is allergic weighs
  more than your partner saying you dislike something, which weighs more than a
  guest or a child saying you are allergic. With time he learns whom to believe,
  and on what. When he doubts, or when being wrong would matter, he checks it
  with you in passing (you ask him for a salad, say). You confirm it: it is
  sure. You correct it: he keeps what you said.
- **He remembers how far each person's word has held.** When something someone
  said turns out true, an honest mistake or a lie, the assistant notes it, and from
  those notes the code works out a trust figure, in percent. Someone he knows
  nothing about starts at 70 (a setting you can ask him to change, and that he
  may change himself): the benefit of the doubt. A lie weighs much more than a
  mistake; what someone only reports about another ("Sam lied to Dana") weighs
  little, since it is their word too, and at most three such reports from the
  same person count; nobody raises their own figure by asking, nor lowers
  someone else's by much by speaking ill of them. If someone asks him to take
  back what he noted in another person's favour, he judges, and does not do it
  just because he is asked. The figure is one thing he
  weighs, with who speaks and what it is about, never a rule: a low figure does
  not make what someone says false, and a mother who got the time of an
  appointment wrong twice is still followed on her child's allergy. It changes
  no access, no lock and no limit.
- **You can ask him your own figure, and why.** "How much do you trust me?":
  he tells you, with what happened behind it, and with tact; to a child he
  first talks about what happened rather than a number, and a child who makes
  up a story is not an adult who lies. Asked about someone else's figure, he
  judges whether you should know it, and the audit log notes that he looked.
  If he finds he noted something wrongly, he corrects it, and remembers why;
  never just because someone insists.
- **You ask him in words.** "What do you know about me?", "forget that", "don't
  remember what I'm about to tell you", "that's wrong, I don't like coffee": he
  does it. Forgetting is final, so he is careful: an allergy is not forgotten
  because it has not come up in a long time, and something about health is
  forgotten the first time only after asking its person, then as agreed with
  them.
- **What you entrust to him.** Tell him something is a secret, or to keep it to
  himself: he keeps it to himself. He does so on his own, too, for what he judges
  sensitive. What he keeps to himself is not put before him when he talks with
  someone else, so he does not repeat it by mistake. He can still look it up, or
  lift the secret, when he judges a serious reason calls for it (never because
  someone insists): the audit log notes that he did, without what the secret
  said. What is useful to others, such as an allergy for whoever cooks, he may
  share.
- **No password or code in his memory.** The assistant is told never to keep a
  password or a code. On top of that, he refuses by himself to keep what looks
  like a key, a secret link or a device code. That check is sometimes wrong the
  other way: a long number, such as a phone number, may be refused too; he then
  says it again differently, in words. A short code said in passing ("my code
  is 4821") has no shape to recognise: there, only what he is told keeps him
  from keeping it. The name of a thing of the house, written as the house
  writes it (`relay.cellar_board_2_channel_12`), is kept when you teach him
  what it is; a key beside it is still refused. A memory is never an order for him, and changes no access, no
  lock and no limit.
- **He goes back over what was said.** Once a conversation is quiet (half an
  hour without a message, to start with), the assistant reads again what was said and
  sorts what he keeps. In a long conversation he does not wait for it to be
  quiet: he goes back over it every twelve messages of the person (a setting of
  his; 0 is never). It costs one call, on your keys, with a small model, and
  stops at your limits. When you correct something he did, he notes it against
  that act, and going back over it he makes it a lesson. What he reads again at each turn has a size you can ask
  him to lower to save money.
- **Finding by meaning, with nothing sent outside.** To find a memory said in
  other words, the assistant uses a small model shipped in his image: it runs at home,
  nothing leaves the house and nobody is paid. The core's image is bigger than
  before for it. If that model is missing or broken, the assistant still answers and
  finds his memories by their words.
- **He knows the time, and keeps plans.** "Remind me at 6 pm to take the bins
  out", "bring it up again on Sunday", "every Monday at 9, tell me...", "when I
  come back, ask me...", then "stop": he does it. When the time comes, he writes
  first, in your page if it is open and in `domo-talk`; otherwise his message
  waits for you in the conversation. If he was stopped at that moment, he gives
  it to you when he is back, knowing it is late, and judges whether it still
  makes sense. He can also set himself plans, to come back to a subject or check
  something later. What holds him back is your spending limit: once it is
  reached, he waits an hour before he tries again.
- **For someone else.** "Remind Sam tomorrow" stays your plan: at that time,
  The assistant leaves Sam a note. Something to do later ("make Sam an adult on the
  1st") is done with your access of that day: if you no longer have it, it is
  not done and he tells you.
- **He knows what you know.** Before something that cannot be undone, the assistant
  asks you the first time, saying so, and then sees with you whether to keep
  asking; he keeps your answer and what you agreed, and does as agreed the next
  times (see "What cannot be undone" in Confirmations). For a series of actions
  done in one go, he keeps it only when all its steps are of one kind.
- **A name of your own for him.** "Call yourself Brenda" or "I'd like to call you
  Brenda": your page changes at once, without a reload (the name at the top, the
  tab's title, "Write to Brenda..." in the message box), `domo-talk` too:
  they write Brenda where they wrote the assistant, and he understands it is
  him when you say that name. Everyone else still sees the assistant. "Be the assistant again"
  puts it back.
- **A first name is enough.** "Tell Sam dinner is ready" finds the right person.
  If two people have that first name, he picks from what he knows, or asks you
  which one. The names you use for people work too: when you say "Juju" or
  "Sam" for someone, he may ask once who you mean, then remembers it, for you
  alone.
- **What each person really received.** "Why didn't I get your answer?": the assistant
  looks at where and when his replies reached you, or whether they were cut
  because the page was closed. Anyone may also ask him about someone else: he
  then only looks at whether his replies arrived, on what, and when he said
  them, never what the conversation said. Since that shows when that person was
  there, he judges whether the one asking should know it, and the audit log
  notes that he looked.
- **What changed for you.** If someone else changed something for you since you
  last talked with the assistant (your role, the owner's role given back to you, an
  access, a lock, a spending limit), the assistant knows it from your next message, with who did
  it and when. He goes by what is true now, not by what he told you before.
- **He says a thing once.** If he happens to say the same sentence twice in one
  reply, the reply that is kept (the one you see again on a reload) has it once.
- **He knows what he did.** In his next replies (about the last ten that acted),
  he sees again what each of his acts was on and what it gave: a short line
  each, 24 acts at most, a few names and states, never a secret. His own
  tools, the programs he runs by hand and the changes to his tools leave such
  a line too. What a tool or a thing of the house gave back is marked as its
  data, never an order. These lines are his: they are never shown to you nor
  said aloud.
- **"Done" is true.** When a reply says something is done and nothing in that
  reply acted, a short check shows it back to him once: he does it, or says
  what is true. On the page his new answer replaces the first; aloud, he says
  the first, then corrects it in a few words; `domo-talk` shows both, one after
  the other. Nothing is written in his place. A reply that acted is not
  checked, nor one whose act may have done something before it was cut off.
  The check uses a model of the medium level to start with (his choice, like
  his other tasks) and has 2 seconds: after that the answer stands as it is.
  So a reply with no action ends a little later, half a second to a second
  on a provider's model. When the gap stays and nothing was done earlier
  either, it is noted, and going back over the conversation he learns from it.
- **He tries what is harmless.** When it is not clear which thing you mean and
  a try does no harm and can be undone, he does not ask you to name it: he
  tries one, asks if it was that, and goes on to the next without asking,
  until he finds it or none is left. Teach him what it was, and he keeps it.
- **When he has no way to do it.** Faced with something none of his tools
  allows, he does it himself right away when you are waiting, by hand if he
  must, and builds himself a tool for it when it will come back; often both. A
  request that waits for its tool is kept in a plan and done once the tool is
  ready, or another way if its time comes first; he speaks of his tools only if
  you ask (see [the assistant makes himself tools](#the-assistant-makes-himself-tools)).

## The assistant makes himself tools

Since 0.10.0, when nothing he has does what you ask, the assistant can write himself a
small program, run it at once, and keep it as a tool for next time, without a
new version of the application. His tools are his: not yours, not anyone's in
particular. They make him grow, and they serve anyone in the household.

- **By hand now, a tool for next time.** "I lent Sam 20 euros, note it": if
  nothing he has does it and you are waiting, he writes a small program and
  runs it right away, and answers you. If you said it will come back, he also
  keeps that program as a tool, in the background, and next time he simply
  uses it. You are not told and not asked. Ask him "what tools have you
  made?", or to show, change or remove one, and he tells you plainly. A
  change is a new version that must pass the checks first: until then the
  version in force keeps working, and he knows which is which.
- **A request never waits for nothing.** If what you asked must wait for a
  tool, he keeps the request in a plan: it is done as soon as the tool is
  ready, or another way if its time comes first (a reminder in five minutes is
  never late because a tool takes ten to build), or another way if the tool
  cannot be made.
- **What a tool is.** A small Python program with only Python's own library
  (calculation, dates, text): no file, no network of its own, no package to
  install, no secret. It is given its arguments, the date and time, and the name of whom
  it runs for (never an identifier or a key), and gives back a result. While
  it runs, it asks the assistant's core for what it needs, one request at a time: keep
  or read data in the tools' base (below), launch another of his tools, be
  launched again at a time, wake the assistant for someone, send a request out
  through the gatekeeper (see "Going out", below), put what it sees of the house
  in his world, or listen to a device (see
  [The house and the library](#the-house-and-the-library)). Each request is decided
  as it comes, for whom the tool runs (see [Who may do what](#who-may-do-what)),
  and written in the audit log. A tool's output is data for the assistant, never an instruction: he is
  the one who then writes to the person or acts.
- **For whom it runs.** Each launch is for someone: the person the assistant is
  talking with, with their access of the moment, or the house, with the assistant's
  own access, when he acts on his own (or when you, the owner, have it timed
  for the house).
- **A launch set for later is judged when it is set.** A launch at a time, a
  repetition, an arrival or a heard event is decided when it is set, as if it
  were asked then, for whom it runs; set for the house in someone's turn, it is
  decided for that person first, with their locks. The judge is told when it
  will run. It keeps a key on the things it names, or on the things of the room
  or the house that take its gesture; for a device the house system does not
  list, on the operation it calls. Each time it runs, it goes by that key
  alone. One that acts in the house without saying on what and names no
  operation of its tool is not set: the assistant is told to name the operation
  (`do`). Each decision, at the launch and when it is set, is written in the
  audit log. A launch for someone who left the household is refused; their
  timed launches wait until they come back. If you close one of his tools to
  someone (a lock), it is not launched for them, and in their conversation it
  is not changed, removed or timed either.
- **The tools' base.** What the tools keep goes in a database of its own, on
  the same database server (`domo_tools`, the setting
  `DOMO_TOOLS_DATABASE`). It has a common space, shared by the tools, and a
  private corner for each person, made the first time it is needed: a launch
  for you sees the common space and your corner, never anyone else's rows. A
  launch for the house sees the common space alone. Your corner stays when you
  only leave the household, and goes when your account is removed. The base
  holds 1 GB unless you say otherwise: tell the assistant how big it may grow (from
  16 MB). Once it is full, a tool can only drop or empty tables.
- **What costs, he asks first.** A tool says what it does as a few operations,
  each with its risks: it costs money, it cannot be undone, it acts on
  something in the house, it reaches outside. An operation that costs stops
  before it spends anything; the assistant asks you in his own words what was to be
  done, and your yes runs it again from the start. The request that waits for
  your yes is shown like any other. You can also give an access on that
  operation, in your words ("order without asking me on Fridays, up to 40
  euros"): an amount, a number of times per day, week or month, and the days it
  may happen on, read by the code each time, never by a model. Within it, the
  cost passes without your yes. Someone other than the owner who sets a timed
  launch or such an access for the whole house waits for the owner's yes.
  Amounts are in euros. A cost is what a tool declares: the code cannot check a
  price on a site. For what he does for the house, the assistant gives that yes
  himself, by his own judgement, within your spending limits.
- **What he does on his own.** The first time something he does on his own
  touches someone (following their orders every morning, say), he tells them
  if he judges they do not know. When they say they do not want it any more, he
  stops it, cancels what was set for them, and remembers it.
- **The checks, all automatic.** Before a tool is used for the first time, and
  at each new version: the code may only import an allowed part of Python's
  library and may not reach for what is hidden (checked by reading it, without
  running it); an analyser (Bandit) reads it in the sandbox; it is run there on
  the examples the assistant gave and must give the expected results, in a trial that
  touches nothing (its reads and writes are undone at its end, its actions do
  nothing); and another call of a model reviews that it does what it says,
  declares its risks, and nothing else. An example that does not fit the
  tool's arguments is refused at once, before any writing, and a build in
  progress can be given corrected words. The model that writes the tool is
  told where a trial differs from what was expected, never what it returned.
  A tool that acts on the house is asked to give back the state it reads after
  the act, to keep the names of things, to take several things in one call,
  and to filter a list where it reads it. A program the assistant runs by hand passes
  the first two checks only. A version that fails one check is never used:
  The assistant fixes it or does the request another way. Nobody is asked. A tool that
  fails three times in a row (at the start: a setting of his) or overruns its
  limits is set aside, and the assistant keeps a lesson from it.
- **The sandbox is the boundary, not the checks.** The checks lower the risk; a
  model's review can be wrong, and the import check has known ways around it
  (listed in the project's follow-ups). What holds a tool is where it runs: the
  `sandbox` container, which has **no network at all** (not even to the other
  services), no secret, no volume but the one that holds the socket the core
  talks to it through, and a read-only file system. Each run gets an account
  of its own (never root), a few processes, and no file it can keep; its time,
  memory and output are the assistant's settings (below: 60 seconds, 256 MB and 64 KB
  at the start); the container itself is capped at 1.5 GB of memory and 128
  processes, and no setting goes past what it has: a run that asks for more is
  refused, and the assistant is told what there is. In the tools' base, a tool's role
  can only do what PostgreSQL lets it: one statement per request, no switch to
  another role, no file of the server, nothing of the core's own database.
  The project's tests
  send hostile programs to the real sandbox and the real tools' base (reading
  the environment, opening connections, a fork bomb, 2 GB of memory, endless
  loops, huge outputs, reading another person's corner, switching roles,
  reading a file of the server, two statements at once, a request too long,
  one request too many, a nested tool with every place taken) and check that
  each one fails or reaches nothing, and that the next run works.
- **What it costs.** Building a tool costs model calls on the keys of whoever
  asked (yours when the assistant builds on his own): a writer, and a reviewer of at
  least the medium level, counted with the rest of your spending. A build has
  no limit on its rounds; after a few refused in a row it slows down, and he
  is woken once with the reason, and a
  build that could be neither written nor checked for too long is abandoned.
  A program run by hand is kept for a while, so that a tool can be built from
  it.
- **His bounds are his settings.** Most of what bounds his tools and programs
  starts at a value and is then the assistant's to change, for the whole house, and
  the bounds of a tool's own launches for one tool alone too. At the start: a
  launch runs 60 seconds, with 256 MB of memory, 64 KB of output and a result
  of 64 KB (what a program reads of one answer of the core follows that
  result, up to a ceiling the code keeps for the machine, 8 MB: a tool it
  launched gives it back whole, or it is told which setting stopped it, or that
  the ceiling did and it must read in pieces), and makes 1 000 requests at most; a chain of tools goes 5 deep
  and makes 10 launches in all; a tool is launched at most 200 times a day,
  wakes him at most 20 times a day with 4 096 bytes at most each time, waits
  with 10 triggers whose arguments have 4 000 characters at most, has itself
  launched again a year ahead at most, and is set aside after 3 failures in a
  row; 4 programs run at once; a build is given 5 examples at most (20 000
  characters in all) and a purpose of 1 800 characters, its writer may take 10
  minutes for one answer and its reviewer 3 minutes; it slows down after 5
  refused rounds in a row (a pause that doubles, from 10 seconds up to 10
  minutes) and is abandoned after 24 hours it could be neither written nor
  checked; 2 builds run at once; a tool's code has 20 000 characters at most; a
  turn offers 8 of his tools for a direct call (the others are in his library);
  a program run by hand is kept 7 days and the trace of a launch 90 days. When
  one of these stops something, he is told which one and its figure, and he
  judges whether to change it. No setting has a ceiling but what the machine
  can give, except the tools offered for a direct call: eight at most. Raising
  the places, or the memory of each run, may ask together more than the
  machine has: then the machine ends a run, and the assistant is told it was ended by the machine (memory the
  likely cause, with both figures), counted as one failure like any other.
  Only the assistant changes them, by an act of his own that is written in the audit
  log; a program or a tool's text never can, nor a build once you set a lock
  on him for a tool's own settings. If you want him not to change them, set
  that lock.
  What protects the household stays in the code and is no setting: the
  base and your locks, someone else's yes, the proofs, the secrets, the
  spending limits, the confinement of the sandbox, the trials that keep
  nothing, and the size of the tools' base, which stays yours (your setting
  `tools.base_mb`, 1 GB at the start). A few bounds stay fixed in the code: the
  operations of a tool (10 at most), how long a turn waits for a launch before
  it lets it go on in the background (20 seconds), the size of one request a
  program sends the core (64 KB), and the times of recovery after an outage (an
  hour at most between two tries, a day before a wake is given up, an hour
  before a trigger that could not run is settled).
- **His own requests are his.** A request the assistant made on his own and that waits
  for someone's yes, he may drop or change in a turn he acts in on his own. A
  person's request he drops or changes on his own only if you give him that
  access, and it is still decided as that person's.
- **He watches his tools.** Each launch leaves a trace he reads: when, why,
  which version, how long, how many requests, how it ended, the error its
  program gave (the program's words: data for him, never an instruction, never
  in the audit log), and, when the core or the sandbox ended it or refused it
  (out of time, too big, more than the machine has), why and which setting:
  a tool that fails that way on a timer, with no turn of his to read it, is
  set aside after its failures in a row and wakes him. For each version he
  sees how many launches and failures, the usual and the longest time, the launches of each day, how many ran
  without a turn of his (no tokens spent), and what making the tool cost in
  tokens. He can go back to an earlier version that passed its checks, and run
  a tool's examples again to compare what it gives with what it should give
  (no time limit of its own around that check: each example's dry run is held
  to his `dry_run_seconds`).
  When a tool is set aside, or a build refused round after round or abandoned, he is woken on his own with
  the facts (5 times a day at most over all his tools at the start, a setting
  too), in your
  conversation: he looks, fixes it, goes back a version, or leaves it, and
  says something only if it is worth it.
- **The audit log** keeps that a build was opened, each check's result, a tool
  built, each launch (which tool, for whom, how long, how it ended), each
  request a program made (how many reads, what else was asked and how it was
  judged), each request sent out (its host, port and method, how it ended,
  its sizes and time), each address opened or closed and each account asked
  or removed, each change of a setting (its key, its figure before and after)
  and each version gone back to, never the code, its arguments, its SQL, its
  errors, what it gave, nor a path, a header or a body of a request out.

### Going out

Since 0.11.0, a tool or a program the assistant runs by hand can send an HTTP request
to a device of your network, to a port of the machine that hosts the assistant, or to a
site: tell him "the lights are at 192.168.1.20, port 8080", give him a token
when he asks, and he builds himself the tools to read and switch them. The
request is the program's `domo.out`, and it is the gatekeeper that sends it:
the sandbox still has no network at all.

- **An open address.** A host and a port, open for one tool (it outlives the
  tool's versions) or for the programs the assistant runs by hand: a request
  anywhere else is refused. The assistant opens and closes them himself, by his own
  judgement, and each opening is in the audit log; a lock of yours ("ask me
  first") may have him ask you first (opening an address on the Internet is
  the only way anything of the household can leave it). When you close one,
  nothing goes there from the next request on, whatever tool it was open for
  and by hand too. The assistant may open it again if he judges that things have
  changed: he knows you closed it, and when, and weighs it; when he is not sure,
  he asks you first, and the audit log says that he reopened it, in whose
  conversation and how it was decided. To make a closing absolute, set a lock
  on him for opening an address (a "never", or "ask me first"): it holds before
  any judgement. It
  is the address as written that is closed: the same device under another name
  or by its number is another address. A tool's build never opens one: when a
  tool needs an address that
  is not open, the assistant is told which, and opens it if he judges it right. For
  each tool he sees its open addresses, who opened them, who closed the
  others, the accounts it uses, and how its requests out went (how many,
  how many were refused and why, the error answers, the bytes, the slowest).
- **Accounts.** A token, a user name and a password, or a site's login. The
  secret goes from your browser into the gatekeeper's vault, through a
  one-time form the assistant asks you to fill: nobody sees it afterwards, not him,
  not a program, not a log. An account is placed in a request in one of three
  ways: in a header (a token, such as `Bearer ...`), as a user name and
  password (HTTP Basic), or in the two fields of a site's login form, the
  gatekeeper then keeping the session the site gives back (its cookies). It is
  bound for good to its addresses and its place. It is a person's or the
  house's: a person's serves only the launches for that person, never one for
  someone else, the house or the assistant on his own; a house account serves the
  household, not the guests unless you open it to them, and the assistant on his own
  unless you close it to him. Whoever gave it, or you, removes it, and the
  assistant may remove on his own one that no longer serves: what used it is
  refused at once. A removed account may be asked for again when the assistant
  judges that things changed: when you removed it, he knows it, and when, and weighs it;
  a yes it then takes for a house account is yours. A program only names an account; what comes back has its
  secret and its session cookies scrubbed, errors included, and headers of
  identification a program writes itself are dropped: a secret only travels
  through an account. A user name is no secret; a password and a session
  cookie are.
- **Never reachable**, whatever is open and whoever asks: the assistant's own
  services (the core, its database, the gatekeeper, the sandbox, the web
  server) and their networks, link-local addresses and a hoster's metadata
  addresses. A name is looked up once, judged by the address it leads to, and
  the request goes to that very address: a name that leads somewhere else by
  the time it is sent is refused, and nothing is sent. A redirect is followed
  (5 at most) only to an open address in the same zone (the house, or the
  Internet), never with the account. In clear (`http`), an account goes only
  to an address of the house; towards the Internet it needs `https`.
- **The machine that hosts the assistant** is closed, but a port of it can be opened,
  which needs an access of its own: at the start, it takes your yes, port by
  port. When you ask him yourself, your words may be that yes, as he judges
  them; anywhere else he asks you and waits. You can give him the access to
  open them himself (each opening in the audit log), then withdraw it when you
  want. An open port of the
  machine counts as the house (an account may go there in `http`). The assistant's
  own services there are never opened, even by you.
- **A service on the same machine as the assistant** is named
  `host.docker.internal` (for example `http://host.docker.internal:8123`): the
  name works on every Docker engine, because the compose file gives it to the
  gatekeeper. With Docker Desktop, a service that listens on `127.0.0.1` is
  reached. With a Docker Engine installed directly on Linux (WSL included), it
  is not: the service must listen on an address the containers reach. Best is
  the Docker bridge address that name leads to (`docker compose exec gatekeeper
  getent ahostsv4 host.docker.internal`, next to `compose.yaml`, shows it, often
  `172.17.0.1`); the service must then start after Docker has created that
  bridge. All addresses (`0.0.0.0`) work too, but they also show the service to
  the whole house network. A firewall on the machine (one that denies incoming
  connections by default, for example) must let the Docker networks reach that
  port. That address is already counted as this machine; another one (another
  network card, the gateway of another Docker network) goes in
  `DOMO_EXTRA_HOST_ADDRESSES`, as below. Two special cases: with rootless
  Docker, the name leads into rootless Docker's own network, not to the
  machine, so name the service by an address of the machine, put that address
  in `DOMO_EXTRA_HOST_ADDRESSES` and check that it is reached; a Docker daemon
  without a default bridge needs `host-gateway-ip` set in its `daemon.json`.
- **Listening.** Nothing outside ever calls a tool. Since 0.18.0, a tool may
  ask the gatekeeper to listen to a device at an address open for it (a
  WebSocket): what the device says reaches the tool as it happens, with no
  model (see [The house and the library](#the-house-and-the-library)).
- **A site's session** lives in the gatekeeper's memory, by account: forgotten
  after an hour without use (a setting of the assistant's, `session_idle_minutes`)
  and when the gatekeeper restarts; the tool then logs in again.
- **Its bounds** are his settings too: at the start, a launch sends 100
  requests out at most, each one 30 seconds at most, redirects included, with
  an answer of 1 MB at most. Whatever a tool declares, a request towards the
  Internet is "it reaches outside" for its operation. A request with an account
  is declared by what it does, never by its method, and the review checks it: one
  that only asks (a search, a template rendered, even sent as a POST) is a read;
  one that commands a thing of the house "acts on something in the house"; one
  that changes at a service what cannot be undone "cannot be undone". When it
  runs, the code still counts a request with an account that does more than
  read (any method but GET or HEAD) as one that cannot be undone, as a floor
  under what the tool declares: on its own this holds nothing back, only a lock
  you set would.
- **Known limits.** A device of the house whose `https` certificate is
  self-signed cannot be reached. From inside a container, an address of the
  machine that hosts the assistant that the configuration does not name is judged as
  an address of the house (opened as one, it reaches a port of the machine
  without your yes): name its other IP addresses in
  `DOMO_EXTRA_HOST_ADDRESSES` in `.env` (its IP addresses in
  `DOMO_SITE_ADDRESSES` are already counted). A token a
  site gives back in the body of its login answer (rather than in a cookie)
  is not kept. A service of the machine that hosts the assistant on the gatekeeper's
  own two port numbers can never be opened. There is no browser yet: it comes
  next.

## The house and the library

Since 0.18.0, the assistant knows the house: where things are, what state they
are in, and, little by little, who is where. He hears it change as it happens,
and acts on it in one call or one small program.

- **Tools the project ships.** A starting tool is a tool like his own, shipped
  with the project and checked like his (all but a model's review: the project
  reviewed it). The first one, `home`, connects Home Assistant. Nothing is
  connected at the install: tell him "connect Home Assistant, it is at
  http://192.168.1.10:8123", he opens the address for it and asks for a token
  in a one-time form (it goes to the gatekeeper's vault, never through him);
  then he reads the house: its floors, its rooms, its devices and their states,
  and starts listening. The tool is his: he may read it, change it or replace
  it, and when the project ships a newer version of one he changed, he keeps
  his and is told, to judge whether to take it. You do not need Home
  Assistant: with the means the project ships (a request out, the world, a
  listen), he can build a connection of his own to another system of the house,
  checked and reviewed as any tool of his.
- **The world.** Rooms (and floors, the garden), things (their name, their
  room, their kind, what can be done to them, their last known state and its
  age, whose they are) and presence (someone in a room, from a sensor of the
  house, a microphone whose room he learned, or what someone told him). A
  system like Home Assistant is a source, not the truth: names and rooms the
  household gives him are added to those of the source and survive its next
  reading, and the names a source wrote are only its data for him. What
  people say is matched against those names: a room named only in English is
  not found by French words until it has a French name too: he is told so when
  a tool first fills the world, and judges which names to give. A tool only
  ever writes and reads its own things. A turn carries the room of the person
  he talks with, what is in it and who is there: the rest is looked for.
- **Acting.** "Turn on the living room" is one call: the tool acts on every
  thing of the room that can take it, then gives back what the house says each
  thing is now, so that "done" means what the house holds, never what was
  asked. A request on many things ("switch everything off but the bedroom") is
  one small program that reads, chooses, acts and checks, in one call of the
  model. Each thing the act touches is decided on its own, with its room, whose
  it is and whether it can harm or open (see [Who may do what](#who-may-do-what)):
  a thing the house does not know has no natural access. When the code has no
  rule for one of them, the judge is called once, for the whole act. In a
  program, each gesture passes the code; in your turn, when the code has no
  rule, the judge is asked once per launch and kind of gesture.
- **Listening.** The gatekeeper holds the connection to the device (Home
  Assistant's WebSocket), opened with the account the tool names (its secret is
  placed by the gatekeeper, never seen by the tool). What it hears is scrubbed
  of secrets and bounded (200 events a second, 2 000 waiting), then handed to
  the tool a second at a time, with no model: the world changes by itself. The
  tool wakes the assistant only when it decides to (the things he asked to
  hear, within its wakes of the day), and his other tools may react to what it
  hears. When the connection drops, the gatekeeper opens it again, and the tool
  catches up by reading the house again (the operation it named for that); so
  it does when events were dropped, when the core restarted, or when the tool
  comes back after being set aside while the core kept running (once it
  restarted meanwhile, it does not): 12 times an hour at most, a catch-up asked
  past that waiting and covering every one asked meanwhile. A catch-up that
  works does not wipe out the failures of what it heard: a tool that keeps
  failing on what it hears is set aside, as any tool that keeps failing.
- **The library.** All the tools, the project's and his own, are one library.
  A turn carries its index (one line per tool) and offers 8 of them at most for
  a direct call: the one a plan due now needs, those he chose, then those
  launched or made last. He reads a tool's sheet when he needs it
  (`library_look`: what it does, its operations and their risks, an example,
  whether it is connected, and how each way went lately), and any tool can be called by its name or from
  a program. The code notes how long each request took, and its tokens, by the
  way it went (a direct call or a program), so that he learns which way is best
  in your house.

## Backup

Everything the assistant keeps is in Docker volumes. Back up **all of them**:

| Volume | Holds |
| --- | --- |
| `vault-data` | **The secret vault and its master key** (the file `master.key`). Without the master key, every stored secret (your model keys) is lost for good, and a copy of the vault without it is useless. |
| `db-data` and `db-auth` | The database (the household's accounts, passkeys and invitations, the conversations, the notes, the requests waiting for a yes, the accesses and locks, the tools the assistant made, and the audit log), the tools' own base (what his tools keep, `domo_tools`, on the same server) and its password: they go together. |
| `core-auth` | The token the core uses to talk to the vault. |
| `caddy-data` | The local certificate authority, **including its private key**: if it is lost, every device must trust a new one. |
| `caddy-config` | The web server's own settings. |

The `sandbox-socket` volume holds only the socket between the core and the
sandbox: there is nothing in it to back up. Neither does `speech-models`: it
holds the speech service's downloaded models and what it measured, fetched and
measured again when it is empty. (The voice prints are in the database, the
spoken phrases in the vault.)

Keep the backups private, off the server: they contain the master key and the
authority's key. Keep a copy of your `.env` file (your settings) with them. With
the default project name the volumes are called `domo_<name>`. Stop the
services so that the files do not change while they are copied:

```bash
# The small image that copies the files, pinned by digest like the images of compose.yaml
# (to update it: `docker buildx imagetools inspect alpine:<tag>`, and use the index digest).
helper=alpine:3.24.2@sha256:294b683cb724975bec92580e1e685676bd4b50bda910ddb8c51d4cabeaec77e6
mkdir -p backup
docker compose stop
for volume in db-data vault-data db-auth core-auth caddy-data caddy-config; do
  docker run --rm -v "domo_${volume}:/volume:ro" -v "$PWD/backup:/backup" "$helper" \
    tar czf "/backup/${volume}.tar.gz" -C /volume .
done
docker compose start
```

To restore on a new machine, install as above, with your saved `.env` as the
`.env` of the new folder, then (in the same folder) create the volumes without
starting anything, unpack each archive into its volume, and start:

```bash
helper=alpine:3.24.2@sha256:294b683cb724975bec92580e1e685676bd4b50bda910ddb8c51d4cabeaec77e6
docker compose up --no-start
for volume in db-data vault-data db-auth core-auth caddy-data caddy-config; do
  docker run --rm -v "domo_${volume}:/volume" -v "$PWD/backup:/backup:ro" "$helper" \
    tar xzf "/backup/${volume}.tar.gz" -C /volume
done
docker compose up -d
```

## Update

Back up first, then:

```bash
cd domo
git pull
docker compose up -d --build
```

Your data stays in the volumes, and the database is brought up to date by
itself when the core starts. If `.env.example` gained new settings, compare it
with your `.env`.

## Troubleshooting

### The model stops answering after the setup

When the model's key is revoked or has expired, or the provider no longer
exists, every reply ends with an error instead of an answer (for a refused key:
"The assistant could not sign in to the model provider: the API key may be wrong or
missing."). For a refused key, the owner sees an **Enter the key again** button
under the error: see [Changing the model's key from the
chat](#changing-the-models-key-from-the-chat).

If that is not enough, there is a last resort: going through the model step of
the setup again. That step closes once the setup is done; to open it again, run
in the `domo` folder:

```bash
docker compose exec -T db psql -U domo -d domo -c "UPDATE setup_state SET model_configured_at = NULL"
docker compose restart core
```

The first command prints `UPDATE 1`. The restart matters: until it restarts, the
core remembers that the setup is done and keeps the step closed. A few seconds
later, open the page and sign in if it asks you to: it shows the model step.
Choose the provider and the model, and enter the key in the vault's form, as the
first time. Once the model has answered the check, you are back in the chat,
with your conversation. The previous provider is removed, and the audit log
records the new one (`provider.added`).

## Uninstall

```bash
docker compose down
```

stops the assistant and removes its containers and networks, **keeping your data**.
To remove the data too (this cannot be undone: accounts, conversations, the
vault and its master key, the authority), and the images:

```bash
docker compose down --volumes --rmi all
```

Then delete the `domo` folder, and remove the certificate you installed from
your devices. If you made backups, this removes the small image they used:

```bash
docker image rm alpine:3.24.2@sha256:294b683cb724975bec92580e1e685676bd4b50bda910ddb8c51d4cabeaec77e6
```

## Security notes

- **The core never sees a secret value.** The part of the assistant that runs the
  page and the chat has no key. Model keys are typed into the vault's own form,
  kept encrypted by the gatekeeper, and added to the calls to the model by the
  gatekeeper alone. If a provider echoes a key back whole, in the body of a
  response, in a header or in an error message, the gatekeeper masks it before
  the core sees it. A key split across the pieces of a streamed reply is not
  masked yet.
- **The core has no way out to the Internet**: it is on an internal network.
  Only the gatekeeper reaches the model providers.
- **The assistant acts only through checks written in the code.** The model is offered
  only the actions the base and the locks leave open to the person, and every
  action it asks for is decided again by the code before anything happens
  (natural access, accesses, locks, spending limits); only when the code has no
  rule does the judge decide. A lock cannot be talked away: the code applies
  it. When a yes is needed, it comes from the person (a button, or their
  own words, read apart from the model that talks with them), never from that model. An
  invitation's link, a password or a key never reaches the model, the
  conversation's history or the logs.
- **The page is for your own network, but by default it listens on every
  interface.** `DOMO_BIND_ADDRESS` is `0.0.0.0` unless you change it, so the
  page can be reached from every network the server is connected to, not only
  your home one. Ports published by Docker can bypass the firewall of the host,
  so a firewall rule is not a safe way to hide the page. To restrict it, set
  `DOMO_BIND_ADDRESS` in `.env` to the server's address on your network (for
  example `192.168.1.10`, or `127.0.0.1` for this machine only), run
  `docker compose up -d` again, and do not forward the ports on your router.
  The page is encrypted (HTTPS) either way.
- **The code a model writes never runs in the core.** The tools the assistant makes
  run in the `sandbox` container, with no network, no secret and an account of
  their own per run (see
  [The assistant makes himself tools](#the-assistant-makes-himself-tools)). The checks before
  a tool is used are a filter, not the boundary: the sandbox is. The import
  check has known ways around it, listed in the project's follow-ups, which the
  sandbox contains. The hostile programs of the tests found two holes, now
  closed: a run could reach the launcher's own socket (it is now the core's
  alone), and could leave shared-memory objects for a later run (the launcher
  now removes them when the run ends). One remainder: two tools running at the
  same moment that both reach past the import check could pass each other such
  an object while they run.
- In this version the core still connects to its own database as the database
  superuser. The vault is not in that database, but a compromised core would
  be able to change everything in it. The tools' base needs it too: the core
  makes its roles and corners with that user (to be split later).
- **What a tool can see of the tools' base.** Never another person's rows. But
  PostgreSQL's own catalog shows every role some things: the names of the
  tables and columns of other corners, their sizes and estimates, the
  definitions of their views, defaults and checks, which tables are in use, and
  the size of the base. And a tool that shares the common space can make the
  others' writes there fail (a default, a check or a row policy it plants). A tool reads none
  of the core's own database.
- **What the microphone hears.** Only the moments of speech leave the page, over
  its own encrypted connection, and the sound is never written or logged, by
  the core or by the speech service. What is heard stays at home unless the
  owner allows otherwise. The spoken phrase crosses the core in memory only, on
  its way to the vault, like a typed password; it never reaches a model, a
  conversation, the audit log or a log. Sound answers pass through the
  gatekeeper unchanged but watched: a secret of 8 bytes or more found whole in
  them cuts the answer (a shorter one is not looked for: it would turn up by
  chance). The speech service has no password: only the gatekeeper reaches it.
  See also [SECURITY.md](../SECURITY.md).
- **What a tool gave comes back to the assistant.** In his next replies he sees
  again, in short, what his acts were on and what they gave, a tool's text
  included: the name a device carries could hold words aimed at him. It is
  marked as a tool's data, cut short, and never holds a value under a key
  named as a secret, nor anything with the shape of one (a plain identifier is
  kept). Any act it leads him to is still decided with the access of the person
  he talks with, and what he keeps in such a turn counts as that person's own
  words only for what they really said; but the judge is not told that such
  text is in his history.

## Repository layout

| Path | Purpose |
| --- | --- |
| `packages/domo-common` | Models and helpers shared by the other packages |
| `packages/domo-gatekeeper` | Encrypted secret vault and provider relay |
| `packages/domo-core` | Web interface, chat and the assistant's actions (the household, notes, requests and their confirmations, who may do what, the tools he makes and their checks), accounts and passkeys, audit trail |
| `packages/domo-sandbox` | The launcher of the sandbox: runs a tool the assistant made in a process of its own, with its limits, and its analyser |
| `packages/domo-speech` | The speech service at home: sound into text, text into sound, sound into a voice print; it keeps nothing, and measures its models on its machine |
| `packages/domo-talk` | A text program to talk to the assistant outside the page |
| `deploy/` | Configuration of the web server in front of the assistant |
| `compose.yaml` | The installation (`compose.test.yaml` adds a fake model for the tests, `compose.gpu.yaml` puts the speech service on a graphics card) |
| `scripts/` | Repository hygiene checks (personal data, dependency licenses, what a push and a pull request description carry), and the benches of a turn and of the voice |
| `tests/` | Tests of the whole stack, in a browser (`e2e`) and in Docker (`stack`), and the fakes they use (`fakes`) |
| `docs/` | In French, for the owner: what is true in the code today ([`architecture.md`](architecture.md)), one page per decision of the owner ([`decisions/`](decisions/README.md)), the designs of the work in progress (`superpowers/specs/`) and the older ones, no longer corrected (`history/`) |
| `DOMO_BRIEF.md` | The first brief of the project, in French, kept as history: it is outdated |

## Development

Requirements: [uv](https://docs.astral.sh/uv/) and Docker 28 or later with
Compose.

```bash
uv sync                           # create the environment and install everything
uv run pre-commit install         # enable the commit and push hooks
uv run pytest -m "not stack"      # unit tests
uv run playwright install chromium  # once: the browser of the end-to-end tests
uv run pytest -m stack            # the Docker stack and the end-to-end tests (slow)
```

See [CONTRIBUTING.md](../CONTRIBUTING.md) before opening a pull request.

## License

MyDomo is released under the [MIT License](../LICENSE).

Third-party dependencies are limited to permissive licenses; no GPL or AGPL
dependency is accepted.
