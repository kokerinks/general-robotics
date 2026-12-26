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

.venv/bin/python -m cloud_service.server                          # terminal 1

export SSL_CERT_FILE=cloud_service/cert.pem                       # terminals 2 and 3
ROBOT_TOKEN=<robot token> .venv/bin/python -m robot.robot robot-1 # terminal 2
USER_TOKEN=<user token> .venv/bin/python -m user.cli list         # terminal 3
USER_TOKEN=<user token> .venv/bin/python -m user.cli connect robot-1
```

`SSL_CERT_FILE` makes the robot and user trust the development certificate.

Once `connect` says the session is ready, type `forward`, `backward` or `stop` and press Enter. Ctrl-C ends the session.

Each program prints every message it receives. The player's output appears in terminal 1, labelled with its robot's ID.

## Testing

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

## Assumptions

Robots and users:

- An admin registers users and robots, and copies each token to its owner.
- Each robot has one owner. Only the owner can see it or connect to it.
- A robot can run our Python program (e.g. an onboard Linux computer).
- If two copies of a robot run with the same ID, the newest one is the real one.

Sessions:

- The "player" is the pub/sub server that the cloud starts for each user-robot connection. It runs as its own process.
- A user connects to one robot at a time, and a robot accepts one user at a time.
- The user, robot and player can reach each other directly over the network.
- The sensor measures the distance in cm to whatever is in front of the robot. Below 10 cm, a collision is likely, so the player marks the reading as `too close`.
- The player only warns. The user decides whether to stop the robot.

Deployment:

- There is one cloud server, so SQLite and in-memory robot status are enough. Several servers would need a shared database (e.g. PostgreSQL) and a shared store for status (e.g. Redis).
