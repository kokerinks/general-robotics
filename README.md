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

Requires Python 3.11 or later.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

.venv/bin/python cloud_service/server.py    # terminal 1
.venv/bin/python robot/robot.py robot-1     # terminal 2
.venv/bin/python user/cli.py list           # terminal 3
```

## Testing

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

## Known limitations

- Robot status is kept in memory. After a cloud restart, offline robots are missing from the list until they reconnect.
- A robot that freezes and then resumes can take about 10 seconds to notice its connection was dropped and reconnect.
