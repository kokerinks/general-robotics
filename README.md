# General Robotics Take-Home

## Structure

```
.
├── cloud_service/   # Cloud server
├── robot/           # Robot simulator
├── user/            # User client
├── tests/
└── README.md
```

## Running

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Each command prints a token once. Restart the cloud after registering.
.venv/bin/python cloud_service/register.py user alice
.venv/bin/python cloud_service/register.py robot robot-1 --owner alice

.venv/bin/python cloud_service/server.py                          # terminal 1
ROBOT_TOKEN=<robot token> .venv/bin/python robot/robot.py robot-1 # terminal 2
USER_TOKEN=<user token> .venv/bin/python user/cli.py list         # terminal 3
```

Traffic is not encrypted yet, so keep the cloud on localhost.

## Testing

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
