"""Practice the task API using an existing local learning account. No automatic confirmation."""

import argparse
import time
from getpass import getpass
from typing import Any
from uuid import uuid4

import httpx


def post(
    client: httpx.Client, path: str, body: dict[str, Any], key: str | None = None
) -> dict[str, Any]:
    response = client.post(path, json=body, headers={"Idempotency-Key": key or str(uuid4())})
    if not response.is_success:
        raise SystemExit(response.json().get("detail", "请求失败"))
    return dict(response.json())


def prepare(client: httpx.Client, conversation: str) -> dict[str, Any]:
    body = {"conversation_id": conversation, "month": "2027-01"}
    key = str(uuid4())
    task = post(client, "tasks", body, key)
    duplicate = post(client, "tasks", body, key)
    if duplicate != task:
        raise RuntimeError("重复创建响应不一致")
    print("r1 重复请求返回同一任务", task["id"])
    path = "tasks/" + task["id"]
    job = post(
        client,
        path + "/resume",
        {
            "conversation_id": conversation,
            "expected_revision": 1,
            "action": "generate",
            "confirmed": True,
        },
    )
    print("r2 等待计算", job["status"])
    for _ in range(120):
        task = client.get(path).raise_for_status().json()
        if task["status"] != "running":
            break
        time.sleep(0.25)
    if task["stage"] != "plan_comparison":
        raise SystemExit("请检查 Worker 或稍后读取任务 " + task["id"])
    ids = task["state"]["candidate_ids"]
    candidate = ids[min(1, len(ids) - 1)]
    print("r3 候选数量", len(ids))
    return post(
        client,
        path + "/resume",
        {
            "conversation_id": conversation,
            "expected_revision": 3,
            "action": "select",
            "candidate_id": candidate,
        },
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["prepare", "restore", "continue", "list", "jobs"])
    parser.add_argument("task", nargs="?")
    args = parser.parse_args()
    with httpx.Client(
        base_url="http://127.0.0.1:15173/api/v1/",
        headers={"X-ForgePilot": "web"},
        trust_env=False,
        timeout=15,
    ) as client:
        try:
            login = client.post(
                "auth/login",
                json={"username": input("学习账号：").strip(), "password": getpass("密码：")},
            )
            if not login.is_success:
                raise SystemExit("登录失败，请先注册本地学习账号")
            if args.mode == "list":
                for row in client.get("tasks").raise_for_status().json():
                    print(
                        row["id"], row["month"], row["stage"], row["status"], "r", row["revision"]
                    )
                return
            if args.mode == "prepare":
                chat = post(client, "conversations", {"title": "4.3 练习 A"})
                task = prepare(client, chat["id"])
            else:
                if (
                    not args.task
                    or len(args.task) != 32
                    or not all(c in "0123456789abcdef" for c in args.task)
                ):
                    raise SystemExit("请提供 list 中的 32 位任务编号")
                path = "tasks/" + args.task
                if args.mode == "jobs":
                    for job in client.get(path + "/jobs").raise_for_status().json():
                        print(
                            job["strategy"],
                            job["status"],
                            "第",
                            job["attempt"],
                            "次",
                            job["error"] or "",
                        )
                        print(
                            "开始",
                            job["started_at"],
                            "心跳",
                            job["heartbeat_at"],
                            "结束",
                            job["finished_at"],
                            "重试",
                            job["retry_at"],
                        )
                    return
                task = client.get(path).raise_for_status().json()
                if args.mode == "continue":
                    if "select" not in task["allowed_actions"]:
                        raise SystemExit("当前任务不能改选")
                    chat = post(client, "conversations", {"title": "4.3 练习 B"})
                    task = post(
                        client,
                        path + "/resume",
                        {
                            "conversation_id": chat["id"],
                            "expected_revision": task["revision"],
                            "action": "select",
                            "candidate_id": task["state"]["candidate_ids"][0],
                        },
                    )
            print("任务", task["id"], "版本", task["revision"], task["stage"], task["status"])
            cid = task["state"]["selected_candidate_id"]
            print("已选", cid, "允许动作", task["allowed_actions"])
            if cid in task["candidates"]:
                print("缺口", task["candidates"][cid]["metrics"]["gaps"])
        finally:
            if client.cookies.get("fp_session"):
                client.post("auth/logout")


if __name__ == "__main__":
    main()
