<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.png">
    <img src="docs/assets/banner-light.png" alt="MyDomo. An AI that moves in with you, and learns your home." width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/Kylian-MB/mydomo/actions/workflows/ci.yml"><img src="https://github.com/Kylian-MB/mydomo/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-1f5fbf" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/runs%20on-your%20hardware-1f5fbf" alt="Runs on your hardware">
  <img src="https://img.shields.io/badge/status-young%2C%20in%20active%20development-e0a030" alt="Status: young, in active development">
</p>

<p align="center">
  <a href="#try-it">Try it</a> ·
  <a href="#what-makes-him-different">What makes him different</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#where-the-project-stands">Where it stands</a> ·
  <a href="docs/guide.md">Full guide</a> ·
  <a href="README.fr.md">Français</a>
</p>

**MyDomo is a self-hosted AI assistant for a whole household.** He is called Domo
until you give him another name. On the first day he knows nothing: not your
home, not your people, not even what you will need him for. You talk to him in
plain words, typed or aloud. He learns who lives there, remembers what matters,
runs the house, and when he has no tool for what you ask, he can write one.

<p align="center">
  <img src="docs/assets/demo.gif" alt="A conversation with Domo: he turns on the living room, plans a reminder, leaves a note for Alex, then turns everything off." width="760">
  <br>
  <sub>The real interface, on a simulated house. Domo's sentences are scripted and the waits are cut for this demo; the actions really run.</sub>
</p>

## What you can say to him

| You say | What he does |
| --- | --- |
| *"Connect Home Assistant, it's at 192.168.1.10."* | Asks for a token in a one-time form, then discovers your rooms and devices and listens to them. |
| *"We're going to bed, turn everything off."* | Switches it all off, then reads the house again to check that it is. |
| *"Sam is staying with us for 3 days."* | Makes a guest invitation that ends by itself. |
| *"The neighbour may open the garage until Sunday."* | Gives that access, and only until Sunday. |
| *"No console for the children after 8 pm."* | Sets a lock. Pleading doesn't lift it: it is a rule in the code, not a line in a prompt. |
| *"I lent Alex 20 euros, note it."* | Has no tool for that? He writes a small program, uses it, and can keep it for next time. |
| *"Remind me tomorrow at 8 to water the plants."* | Plans it, and comes back to you by himself. |

There are no menus to learn and no automations to write. You talk.

## What makes him different

- **He starts from zero and grows.** No preset personality, no rooms to declare,
  no list of routines. What he knows, he learned in your home.
- **He knows people, not just devices.** Adults, children, guests: each has their
  own conversation and their own access. He keeps track of who told him what, and
  how far to believe it.
- **He uses judgement, inside limits that are code.** Someone who lives there
  and is in the living room may ask for the light, as they could press the switch.
  Opening the front door is another matter. Locks and spending limits are rules in the code, not wishes in a
  prompt.
- **He makes his own tools.** When nothing he has does the job, he can write a
  program, have it checked, and keep it.
- **He can hear and speak.** Speech is turned into text, and text into speech, on
  your own machine. The sound is never saved.
- **Your keys stay yours.** They go from your browser into an encrypted vault.
  The part of Domo that talks to you cannot read them.
- **You choose the AI.** Anthropic, OpenAI, Google, or a model running at home
  behind an OpenAI-compatible server. He picks the right model for each task and
  keeps to the budget you set.

<table>
  <tr>
    <td width="50%"><img src="docs/assets/household.png" alt="The household page: the people Domo knows, their role and the invitations that wait."></td>
    <td width="50%"><img src="docs/assets/audit.png" alt="The audit log: every important action, who asked for it and how it was decided."></td>
  </tr>
  <tr>
    <td align="center"><sub>The people of the household, kept by Domo himself</sub></td>
    <td align="center"><sub>Every important action, in a tamper-evident log</sub></td>
  </tr>
</table>

### Do I need Home Assistant?

No, but they go well together. Home Assistant knows how to talk to your devices;
MyDomo is the one you talk to, who knows the people, remembers, and decides. He
ships with a tool that connects the two.

## Try it

You need an always-on computer running **64-bit Linux**, **Docker 28 or later
with Compose**, `git`, and an API key from an AI provider (or a model of your own
behind an OpenAI-compatible server).

```bash
git clone https://github.com/Kylian-MB/mydomo.git domo
cd domo
cp .env.example .env      # then set DOMO_SITE_ADDRESSES to your server's address
docker compose up -d      # the first start builds the images: a few minutes
docker compose logs core | grep "setup code"
```

Open `https://<your server's address>:8443`, type the setup code, choose your
model, and say hello. The [guide](docs/guide.md#install) has every detail:
requirements, settings, voice, backup, updates.

### The browser warning

The first time, your browser says the connection is not private. That is
expected: the page is encrypted with a certificate your own server made. Continue,
or install the certificate once on each device:
[the guide explains how](docs/guide.md#the-browser-warning), for Android, iPhone,
Windows, macOS and Linux.

## How it works

```mermaid
flowchart LR
    you(["You, by text or voice"]) --> edge["Web page<br/>(HTTPS)"]
    edge --> core["<b>Core</b><br/>conversation, memory,<br/>people, decisions"]
    core --> db[("Database")]
    core --> sandbox["<b>Sandbox</b><br/>runs the tools<br/>he writes"]
    core --> gate["<b>Gatekeeper</b><br/>vault, the only<br/>way out"]
    gate --> ai["The AI model<br/>you chose"]
    gate --> home["Your devices,<br/>Home Assistant"]
    gate --> speech["Speech,<br/>on your machine"]
```

The core, which thinks, has no access to the Internet and never sees a key. The
gatekeeper, which holds the keys, is the only way out. When you ask for something,
code decides first; when the code has no rule, a separate AI call, the judge, says
do it, ask first, or don't.

**What leaves your home:** what you write is sent to the AI provider you choose,
as with any AI service. With a model of your own, it stays with you.

## Where the project stands

MyDomo is **young and in active development** (0.19). It works from end to end and
is covered by thousands of automated tests, but it has not yet lived for months in
a real home. Expect rough edges and changes between versions, and don't make it
the only way to open your door.

- **Works today:** the conversation, memory and reminders, the household and its
  accesses, voice in the browser, Home Assistant, the tools he makes himself.
- **Being worked on now:** speed. He should answer and act as fast as someone
  in the room.

If the idea speaks to you, **star the repository** to follow it, and
[open an issue](https://github.com/Kylian-MB/mydomo/issues) to say what you would
ask him first. It really helps decide what comes next.

## Learn more

| | |
| --- | --- |
| [The guide](docs/guide.md) | Installing, using and understanding everything, in detail |
| [Security](SECURITY.md) | How to report a problem, and what the voice keeps |
| [Architecture](docs/architecture.md) | What the code does today (in French) |
| [Decisions](docs/decisions/README.md) | Why Domo is the way he is, one page per choice (in French) |
| [Contributing](CONTRIBUTING.md) | Propose a change: no permission needed |

## License

[MIT](LICENSE). Use it, change it, make it yours.
