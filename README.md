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

## Testing

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
