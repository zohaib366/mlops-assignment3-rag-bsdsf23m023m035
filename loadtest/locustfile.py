"""Locust load test for the public /query API.
Run headless:  locust -f loadtest/locustfile.py --host http://HOST:8080 -u 25 -r 5 -t 2m --headless --csv results/x
"""
import random

from locust import HttpUser, between, task

QUESTIONS = [
    "What risks are covered under the motor insurance policy?",
    "What are the major exclusions under the home insurance policy?",
    "Does international travel insurance cover medical emergencies?",
    "What documents are required to submit a motor insurance claim?",
    "Does motor insurance cover damage caused by flooding?",
    "What is the difference between domestic and international travel insurance coverage?",
    "Under what circumstances can an insurance claim be rejected?",
    "Does home insurance cover theft? What conditions apply?",
    "Does travel insurance cover damage to a spacecraft?",
    "What is the price of Bitcoin today?",
]


class RagUser(HttpUser):
    wait_time = between(0.5, 1.5)

    @task
    def ask(self):
        with self.client.post("/query", json={"question": random.choice(QUESTIONS)},
                              name="/query", catch_response=True, timeout=60) as r:
            if r.status_code != 200:
                r.failure(f"HTTP {r.status_code}")
