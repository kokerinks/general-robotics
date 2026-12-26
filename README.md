# General Robotics Take-Home

## Structure

```
.
├── benchmark/       # Latency benchmark
├── cloud_service/   # Cloud server and player
├── common/          # Code shared by the programs
├── robot/           # Robot simulator
├── user/            # User client
├── tests/           # unit/ tests one part, integration/ runs the programs together
└── README.md
```

## Running

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Create a certificate for local development.
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj /CN=localhost \
  -addext subjectAltName=DNS:localhost,IP:127.0.0.1 \
  -keyout cloud_service/key.pem -out cloud_service/cert.pem
chmod 600 cloud_service/key.pem

# Each command prints a token once.
.venv/bin/python -m cloud_service.register user alice
.venv/bin/python -m cloud_service.register robot robot-1 --owner alice

cp robot/.env.example robot/.env    # then set ROBOT_TOKEN in it
cp user/.env.example user/.env      # then set USER_TOKEN in it

.venv/bin/python -m cloud_service.server            # terminal 1
.venv/bin/python -m robot.client                    # terminal 2
.venv/bin/python -m user.cli list                   # terminal 3
.venv/bin/python -m user.cli connect robot-1
```

Each service has a `.env.example` listing its settings. Timings are set only on the cloud, which sends them to each robot and user that connects. To run a second robot, give it its own settings: `ROBOT_ID=robot-2 ROBOT_TOKEN=<token> .venv/bin/python -m robot.client`.

Once `connect` says the session is ready, type `forward`, `backward`, `left`, `right`, `stop` or `reset` and press Enter. Ctrl-C ends the session.

To test losing the user, type `starve`. It stops updating the robot, which then stops moving after 2 seconds. `feed` starts the updates again. After 10 seconds without them, the session ends.

The robot is a fake [JetBot](https://github.com/NVIDIA-AI-IOT/jetbot) with the same methods as the real one.

Each program prints every message it receives. The player's output appears in terminal 1, labelled with its robot's ID.

## Security

- **Robot and user to cloud:** TLS, and a token for each robot and user.
- **Between robot, user and player:** encrypted with ZeroMQ's CURVE. Each one makes a new key pair for every session, and the cloud passes the public keys to the other two. Programs without one of those keys are refused.

This relies on the cloud, because it hands out the keys.

## Testing

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest              # everything
.venv/bin/python -m pytest tests/unit   # quick checks only
```

## Benchmark

```bash
.venv/bin/python -m benchmark.latency
```

It takes about 40 seconds, and measures the time from just before a message is sent until the receiver has read and printed it. It runs the real cloud and players, with encryption on, and a process for each robot and user.

Results in ms on an Apple M4 Pro with Python 3.14, sending 100 messages per second on each route:

| Route | 1 session: p50 | p99 | 10 sessions: p50 | p99 |
|---|---|---|---|---|
| User → robot | 0.93 | 2.66 | 0.93 | 4.41 |
| Robot → user | 0.94 | 2.40 | 1.07 | 4.37 |
| Robot → player → user | 1.68 | 3.85 | 1.79 | 5.44 |

The slowest message took 22 ms. Starting 10 sessions at once took 165 ms.

Everything runs on one computer, so this leaves out network delay.

In a separate load test on the same laptop, one cloud server comfortably supported about 600 sessions, each robot sending one reading per second. Each session uses 4 open files, so run `ulimit -n 4096` before starting the cloud to go beyond about 60 sessions on macOS.

## Assumptions

- Each robot has one owner, and only the owner can connect to it. An admin registers both.
- A session is one user, one robot and one player. A robot can only be in one session at a time, but a user can have several, one per robot.
- The user, robot and player can reach each other directly over the network.
- The sensor measures the distance in cm to the nearest obstacle. Below 10 cm is `too close`. The player only warns, but at 5 cm the robot stops by itself and then only accepts `reset`, which puts it back at its starting distance.
- There is one cloud server, so SQLite and in-memory robot status are enough.
