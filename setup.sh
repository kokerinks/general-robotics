#!/bin/bash
# Sets up this repo to run locally, with a user "alice" who owns "robot-1".

set -e  # stop at the first error
cd "$(dirname "$0")"

for file in cloud_service/key.pem cloud_service/cloud.db robot/.env user/.env; do
  if [ -e "$file" ]; then
    echo "error: $file already exists. Delete it if you want to set up again."
    exit 1
  fi
done

echo "1. Installing dependencies"
python3 -m venv .venv
.venv/bin/pip install --quiet -r requirements.txt

echo "2. Creating a certificate"
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj /CN=localhost \
  -addext subjectAltName=DNS:localhost,IP:127.0.0.1 \
  -keyout cloud_service/key.pem -out cloud_service/cert.pem 2> /dev/null

echo "3. Registering alice and robot-1"
user_token=$(.venv/bin/python -m cloud_service.register user alice)
robot_token=$(.venv/bin/python -m cloud_service.register robot robot-1 --owner alice)

echo "4. Saving their tokens in user/.env and robot/.env"
sed "s/^USER_TOKEN=/USER_TOKEN=$user_token/" user/.env.example > user/.env
sed "s/^ROBOT_TOKEN=/ROBOT_TOKEN=$robot_token/" robot/.env.example > robot/.env

chmod 600 cloud_service/key.pem user/.env robot/.env  # only you can read these

echo "Done. The README shows how to start each program."
