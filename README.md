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

.venv/bin/python cloud_service/server.py    # terminal 1
.venv/bin/python robot/robot.py robot-1     # terminal 2
.venv/bin/python user/cli.py list           # terminal 3
```

## Testing

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
