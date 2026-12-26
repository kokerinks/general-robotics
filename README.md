# General Robotics Take-Home

## Structure

```
.
├── cloud_service/   # Cloud server and player
├── common/          # Code shared by the programs
├── robot/           # Robot simulator
├── user/            # User client
├── tests/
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

.venv/bin/python -m cloud_service.server                           # terminal 1

export SSL_CERT_FILE=cloud_service/cert.pem                        # terminals 2 and 3
ROBOT_TOKEN=<robot token> .venv/bin/python -m robot.client robot-1 # terminal 2
USER_TOKEN=<user token> .venv/bin/python -m user.cli list          # terminal 3
USER_TOKEN=<user token> .venv/bin/python -m user.cli connect robot-1
```

`SSL_CERT_FILE` makes the robot and user trust the development certificate.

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
.venv/bin/python -m pytest
```

## Assumptions

- Each robot has one owner, and only the owner can connect to it. An admin registers both.
- A session is one user, one robot and one player. A robot can only be in one session at a time, but a user can have several, one per robot.
- The user, robot and player can reach each other directly over the network.
- The sensor measures the distance in cm to the nearest obstacle. Below 10 cm is `too close`. The player only warns, but at 5 cm the robot stops by itself and then only accepts `reset`, which puts it back at its starting distance.
- There is one cloud server, so SQLite and in-memory robot status are enough.
