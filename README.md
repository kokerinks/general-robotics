# General Robotics Take-Home

## Contents

- [Overview](#overview)
- [Assumptions](#assumptions)
  - [Robot scenario](#robot-scenario)
- [Getting started](#getting-started)
- [Architecture](#architecture)
- [Design decisions](#design-decisions)
- [Connection flow](#connection-flow)
  - [1. Robot connects and sends heartbeats](#1-robot-connects-and-sends-heartbeats)
  - [2. Cloud tracks each robot's status](#2-cloud-tracks-each-robots-status)
  - [3. User lists robots and connects to one](#3-user-lists-robots-and-connects-to-one)
  - [4. Starting the three pub/sub servers](#4-starting-the-three-pubsub-servers)
  - [5. Forming the triangle, and the topics](#5-forming-the-triangle-and-the-topics)
- [Non-functional requirements](#non-functional-requirements)
  - [Error handling and resource management](#error-handling-and-resource-management)
  - [Security](#security)
  - [Scalability](#scalability)
  - [Benchmark](#benchmark)
  - [Testing](#testing)
- [Project structure](#project-structure)

## Overview

This repo implements a real-time data channel between a robot, a user and a cloud service. Users are able to list their robots, connect to a robot with a given `robot_id`, send it commands and receive its sensor data in real time.

## Assumptions

- **Each robot has one owner**, and only the owner can connect to it. An admin registers both once, and there is no command to remove them or replace a token.
- **The robot, user and player can reach each other directly over the network.** We tested everything on one computer. Across different networks, it would need a VPN.

### Robot scenario

The assignment does not say what the sensor's `state` measures, so we made up a simple scenario to keep the focus on the architecture. **The robot drives in front of a wall, and `state` is its distance to that wall in cm:**

![The robot starts 25.5 cm from a wall to its north. Below 10 cm the player reports too close, and at 5 cm the robot stops until it is reset](docs/robot-scenario.svg)

The sensor always measures the distance to the wall, whichever way the robot faces, so driving the robot east or west does not change `state`.

## Getting started

Requires macOS or Linux, Python 3.11 or newer, and OpenSSL. Run everything from the root of the repo.

**1. Set up**

```bash
./setup.sh
```

This installs the dependencies, creates a certificate for local development, and registers a user `alice` who owns `robot-1`.

<details>
<summary>Manual setup (what <code>setup.sh</code> does)</summary>

Install the dependencies and create the certificate:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj /CN=localhost \
  -addext subjectAltName=DNS:localhost,IP:127.0.0.1 \
  -keyout cloud_service/key.pem -out cloud_service/cert.pem
chmod 600 cloud_service/key.pem
```

Register a user and a robot. The robot and user need to be authenticated with the cloud service. `cloud_service.register` creates each one and prints its token, which goes in that program's settings in the next step. Each token is only shown once.

```bash
.venv/bin/python -m cloud_service.register user alice
.venv/bin/python -m cloud_service.register robot robot-1 --owner alice
```

Add the tokens to the settings:

```bash
cp robot/.env.example robot/.env    # set ROBOT_TOKEN
cp user/.env.example user/.env      # set USER_TOKEN
```

</details>

The cloud needs no settings to run locally. `cloud_service/.env.example` lists the ones you can change, such as the heartbeat interval and session timeout.

**2. Run each program in its own terminal**

```bash
.venv/bin/python -m cloud_service.server          # terminal 1
.venv/bin/python -m robot.client                  # terminal 2
.venv/bin/python -m user.cli list                 # terminal 3
.venv/bin/python -m user.cli connect robot-1
```

Once connected, the user receives the robot's raw readings and the player's processed ones:

```
session: session ready: user, robot-1 and player are connected
received: sensor    {"state": 25.5}
received: processed {"state": 25.5, "status": "normal"}
```

The player's output appears in terminal 1, labelled with its robot's ID.

**3. Control the robot**

In the user terminal, the user can key in commands to control the robot:

| Command | Effect |
|---|---|
| `forward`, `backward` | Drives at 2 cm per second, forward being the way the robot faces |
| `left`, `right` | Turns at 90 degrees per second until the next command |
| `stop` | Stops the robot |
| `reset` | Puts the robot back at its start, facing the wall. Needed after it stops itself at 5 cm |
| `starve`, `feed` | Pauses and resumes updates to the robot, to simulate losing the user. The robot stops moving after 2 seconds, and the session ends after 10 |
| Ctrl-C | Ends the session |

To run a second robot, register it and override the settings in `robot/.env`:

```bash
.venv/bin/python -m cloud_service.register robot robot-2 --owner alice   # prints its token
ROBOT_ID=robot-2 ROBOT_TOKEN=<token> .venv/bin/python -m robot.client
```

## Architecture

![The cloud server stores registrations in SQLite and spawns one player process per session. It is connected to the user and robot by WebSocket, while the user, robot and player are connected to each other by ZeroMQ](docs/architecture.svg)

Only session 1 is shown in full. Every session has its own player, user and robot.

| Component | Responsibility |
|---|---|
| **Cloud server** | Authenticates robots and users, tracks which robots are online, and manages the lifecycle of each session |
| **Player** | Runs in the cloud, one per session. Classifies each sensor reading and publishes the result to the user |
| **Robot** | Publishes a distance reading every second and executes commands through a simulated [JetBot](https://github.com/NVIDIA-AI-IOT/jetbot)-style API |
| **User** | CLI for listing robots, connecting to one and controlling it |

## Design decisions

| Decision | Instead of | Why |
|---|---|---|
| **ZeroMQ** between the robot, user and player | A broker, such as MQTT or Redis | The three connect directly, with no server in the middle to run or to add delay |
| **WebSocket** to the cloud | Plain HTTP | The cloud has to send messages to the robot and user, not only answer them |
| **One process per player** | Running players inside the cloud server | A player that crashes or is slow only affects its own session |
| **The robot stops after 2 seconds without the user, but the session ends after 10** | One limit for both | A robot should not keep driving with nobody in control, but a short network drop should not end the session |
| **SQLite and one cloud server** | PostgreSQL, Redis and several servers | Only registrations need to be saved, and there is nothing extra to install. See [Scalability](#scalability) for how this would grow |

## Connection flow

This section illustrates the full connection flow, from a robot coming online to all three components exchanging messages directly.

### 1. Robot connects and sends heartbeats

![The robot logs in, fetches its timings and sends heartbeats](docs/robot-connects.svg)

X = `HEARTBEAT_INTERVAL` (default 2 seconds)

- **The cloud sets the timings.** Robots fetch them on every new connection, so they always match the cloud's and can be changed in one place.

### 2. Cloud tracks each robot's status

The cloud keeps the live state of each robot in memory. Shown as JSON:

```jsonc
{
  "robot-1": {
    "connection_id": "hX3kPq...",       // current WebSocket connection, null if disconnected
    "last_heartbeat": 5021.4,           // when it arrived, in seconds on the cloud's clock
    "instance_id": "9f2c41...",         // which run of the robot program is connected
    "replaced_instances": ["41ab07..."] // earlier runs, which may not return
  },
  "robot-2" : {
    ...
  },
  ...
}
```

- **Live state is kept in memory only.** It changes with every heartbeat and is rebuilt when robots reconnect. Only each robot's ID, owner and a hash of its token are saved, in SQLite.
- **Online or offline is worked out when needed.** A robot that loses power cannot report that it went offline, so there is no field for it. A robot is online if it has a connection and its last heartbeat is less than `OFFLINE_TIMEOUT` (default 6 seconds) old.

### 3. User lists robots and connects to one

![The user lists robots over HTTPS and connects to one over a WebSocket](docs/user-connects.svg)

- **Listing is a single HTTPS request**, since it only needs one answer. Connecting uses a WebSocket, because the cloud also has to send messages to the user during the session.
- **Users only see their own robots.** Connecting to someone else's robot gives the same `robot not found` as one that does not exist, so users cannot find out which robot IDs are taken.
- **The reply comes before setup starts.** The user gets the session ID straight away, and is told separately when the session is ready.

### 4. Starting the three pub/sub servers

![The cloud spawns the player, then exchanges endpoints between the player, robot and user](docs/session-setup.svg)

In steps 2 and 3, the cloud contacts everyone at the same time.

NOTE: The cloud only introduces the three to each other. Once each one has the other two endpoints, they connect directly.

- **The player is started first, as its own process.** The robot and user are only contacted once it is running.
- **An endpoint is an address and a CURVE public key**, which ZeroMQ uses to encrypt the link and check who is connecting. Each server picks a free port and generates a new key pair for every session.

### 5. Forming the triangle, and the topics

With the endpoints exchanged, the triangle forms in three steps:

1. The user, player and robot each subscribe to the other two.
2. Each one waits until the other two have subscribed to it, then tells the cloud that it is connected.
3. Once all three have confirmed, the cloud tells the user and robot that the session is ready.

From then on, they exchange messages directly:

![The robot sends sensor to the player and user, the player sends processed to the user, the user sends command to the robot, and each one sends status to the other two](docs/topics.svg)

- **Step 2 prevents lost messages.** ZeroMQ, the pub/sub library we use, drops messages for subscribers that have not connected yet. So nobody publishes until the other two are listening.

## Non-functional requirements

### Error handling and resource management

#### Before a session

If a session cannot start, the user's program exits with the reason:

| What went wrong | What the user sees |
|---|---|
| The robot does not exist, or belongs to someone else | `robot not found` |
| The robot is offline | `robot-1 is offline` |
| The robot is in another session | `robot-1 is already in use` |
| The player could not be spawned, or another setup step failed | `the session could not be set up` |
| Setup took longer than `SETUP_TIMEOUT` (default 15 seconds) | `setting up the session took too long` |

**The same ID cannot be registered twice.** The second attempt fails with `robot 'robot-1' already exists`, and the first robot keeps its token.

#### During a session

**1. The cloud decides when a session has failed**

Most failures are detected in one place, [`session_checks.py`](cloud_service/sessions/session_checks.py). The cloud checks for these every second, and ends the session if it finds one:

| What went wrong | Session ends |
|---|---|
| The player process stopped | Straight away |
| The cloud stopped hearing from the robot or the user | After `SESSION_TIMEOUT` (default 10 seconds) |
| The robot stopped hearing from the user | After `SESSION_TIMEOUT` |
| The user stopped hearing from the robot or the player | After `SESSION_TIMEOUT` |

The cloud is not part of the triangle, so it cannot check the last two by itself. The robot and user report who they can hear in their heartbeats.

**2. The robot and user protect themselves**

The cloud cannot reach a robot or user that has lost its connection, so they follow two rules of their own:

- **The robot stops moving after 2 seconds without the user.** The session stays on, in case the user comes back.
- **Both end the session after `SESSION_TIMEOUT` without the cloud.**

**3. Reconnecting**

- **A robot or user that is back in time continues the same session.** The user can control the robot in the meantime, since commands do not go through the cloud server.
- **A program that restarted cannot continue its old session**, but the user can start a new one.
- **If the same robot ID logs in twice, the newest login wins**, so a robot that crashed can log straight back in.

#### After a session

However a session ends, everything it used is cleaned up:

- **The robot stops moving**, and can be used again as long as it is online.
- **The robot and user close their pub/sub servers.** The next session gets new ports and keys.
- **The cloud stops the player**, and kills it if it has not exited after 3 seconds.
- **If the cloud itself crashes, its players stop by themselves**, so none are left running.

### Security

| What is protected | How |
|---|---|
| **Traffic to the cloud** | Encrypted with TLS. Only the cloud has a certificate. Locally it is self-signed, so `SSL_CERT_FILE` tells the robot and user to trust it |
| **Direct links** | Encrypted with CURVE\*. Each session uses new keys, exchanged securely through the cloud, so only its members can connect |
| **Logins** | Each robot and user has its own random token, and the cloud only stores a hash of it |
| **Access** | Users only see and control their own robots |
| **Incoming messages** | Any that do not have the expected format are ignored |

\* **CURVE**: ZeroMQ's built-in encryption, which uses key pairs instead of certificates. For every session, the robot, user and player each create a new key pair. They keep the private key and send the public key to the cloud, which passes it to the other two over TLS. Each one then only accepts connections from the two public keys it was given.

### Scalability

#### Current system

The system supports multiple users and multiple robots at the same time:

- **A user can own many robots, and control several at once**, each in its own session.
- **A robot has one owner, and can only be in one session at a time**, so two users can never control the same robot.
- **Sessions are independent.** Each has its own player, so a problem in one does not affect the others.

Commands and readings never pass through the cloud server, so its load depends on the number of robots, users and sessions, not on how much data they send.

#### Scaling for production

To keep the project simple to run and test, everything in the cloud runs on one machine. For a production environment with a growing workload, these are the changes I would recommend:

| Change | Why |
|---|---|
| **1. Run players on other machines** | Every session adds a process, so the players outgrow one machine first |
| **2. Keep robot status and sessions in Redis** | They are in one server's memory today, so a second cloud server could not see them |
| **3. Replace SQLite with PostgreSQL** | SQLite is a file on one machine, so several cloud servers cannot share it |

### Benchmark

Measured on one laptop (Apple M4 Pro, 24 GB of memory, Python 3.14), so network delay is not included. Encryption is on.

#### Latency

**A message takes about 1 ms to arrive, or 2 ms through the player.** Each robot and user sends 100 messages per second, and the time is measured from just before a message is sent until it has been received:

| Route | 1 session: p50 | p99 | 10 sessions: p50 | p99 |
|---|---|---|---|---|
| User → robot | 1.06 ms | 3.72 ms | 0.95 ms | 4.59 ms |
| Robot → user | 0.98 ms | 3.09 ms | 1.06 ms | 4.73 ms |
| Robot → player → user | 1.92 ms | 7.23 ms | 1.84 ms | 5.77 ms |

p50 is the typical message, and 99% of messages are faster than p99. To run it yourself, which takes about 40 seconds:

```bash
.venv/bin/python -m benchmark.latency
```

#### EXTRA -- Number of sessions

A test (script not included) was also written to gauge how many concurrent sessions can run comfortably on the laptop (not representative of production scale, but good for catching bottlenecks on scaling)

**One laptop comfortably runs about 600 sessions at once.** Each robot sends one reading per second, timed from the robot through the player to the user:

| Sessions | Reading: p50 | p99 | Time to start a session: p50 |
|---|---|---|---|
| 100 | 1.2 ms | 6 ms | 105 ms |
| 400 | 1.2 ms | 5 ms | 112 ms |
| 600 | 1.7 ms | 75 ms | 148 ms |
| 700 | 15 ms | 211 ms | 168 ms |
| 800 | 126 ms | 367 ms | 984 ms |

- **The players need far more memory than the cloud server.** At 600 sessions, the players use about 9 GB of memory together, while the cloud server uses 119 MB and 17% of one CPU core.
- **The real limit is likely higher**, since the simulated robots and users run on the same laptop.
- **macOS allows about 60 sessions by default**, because each one uses 4 open files. Run `ulimit -n 4096` before starting the cloud to allow more.

### Testing

**The tests cover whole sessions, not only single parts.** The integration tests start a cloud, robots, users and players, then break something and check that everyone reacts correctly.

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest              # everything
.venv/bin/python -m pytest tests/unit   # quick checks only, about 5 seconds
```

| Tests | What they cover |
|---|---|
| **Unit** (90) | One part at a time, such as the robot simulation, session checks, message format, settings and logins |
| **Integration** (58) | Whole sessions, including the failures below, TLS, reconnecting and the CLI |

Each kind of failure during a session has its own test:

| What we break | How |
|---|---|
| The robot, user, player or cloud | Crash it, and separately freeze it, since a frozen program still looks connected |
| A direct link | Cut it in one direction, for each direction that the session checks rely on |
| The connection to the cloud | Drop it for a short time, and for longer than `SESSION_TIMEOUT` |


## Project structure

```
├── cloud_service/
│   ├── server.py               # entry point: logins, heartbeats and requests
│   ├── register.py             # registers users and robots
│   ├── credentials.py          # users, robots and token hashes, in SQLite
│   ├── robot_registry.py       # live status of each robot
│   ├── settings.py
│   └── sessions/
│       ├── session_registry.py # every session that is on
│       ├── user_session.py     # one session, from setup to end
│       ├── session_checks.py   # decides when a session has failed
│       ├── player_launcher.py  # starts and stops a player process
│       └── player.py           # the player
├── robot/
│   ├── client.py               # entry point
│   └── simulated_robot.py      # the simulated JetBot
├── user/
│   ├── cli.py                  # entry point: list and connect
│   └── client.py               # one session with a robot
├── common/                     # shared code library to be imported by the services
│   ├── cloud_connection.py     # heartbeats and reconnecting
│   ├── session_member.py       # the robot's and user's side of a session
│   ├── pubsub.py               # pub/sub server, used by all three
│   ├── expected_topics.py      # who should hear from whom
│   └── timings.py
├── benchmark/                  # latency benchmark
├── tests/                      # unit and integration tests
├── docs/                       # diagrams and their sources
└── setup.sh
```
