import argparse
import copy
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import Any, Optional

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = PROJECT_ROOT / "src"
for path in (str(PROJECT_ROOT), str(SRC_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from tau2.run import load_tasks
from tau2.utils.utils import DATA_DIR


def _format_http_error(resp: requests.Response) -> str:
    try:
        payload = resp.json()
    except ValueError:
        return (resp.text or "").strip()
    detail = payload.get("detail")
    if detail is None:
        return json.dumps(payload, ensure_ascii=False)
    return str(detail)


def resolve_user_model_id(api_base: str, user_model_id: Optional[str]) -> str:
    response = requests.get(f"{api_base.rstrip('/')}/models", timeout=60)
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data", [])
    if not data:
        raise RuntimeError(f"No model found from {api_base}/models")
    model_ids = [item.get("id") for item in data if isinstance(item, dict) and item.get("id")]
    if not model_ids:
        raise RuntimeError(f"Invalid /models response from {api_base}/models")

    if not user_model_id:
        return model_ids[0]

    if user_model_id in model_ids:
        return user_model_id

    suffix_matches = [mid for mid in model_ids if mid.endswith(user_model_id)]
    if len(suffix_matches) == 1:
        print(
            f"[WARN] user_model_id={user_model_id} not exact; "
            f"use suffix-matched served id: {suffix_matches[0]}"
        )
        return suffix_matches[0]

    contains_matches = [mid for mid in model_ids if user_model_id in mid]
    if len(contains_matches) == 1:
        print(
            f"[WARN] user_model_id={user_model_id} not exact; "
            f"use contains-matched served id: {contains_matches[0]}"
        )
        return contains_matches[0]

    print(
        f"[WARN] user_model_id={user_model_id} not found in served models; "
        f"fallback to first served id: {model_ids[0]}"
    )
    return model_ids[0]


def call_user_vllm(
    api_base: str,
    model_id: str,
    messages: list[dict[str, str]],
    temperature: float,
    max_tokens: int,
) -> str:
    payload = {
        "model": model_id,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    response = requests.post(
        f"{api_base.rstrip('/')}/chat/completions",
        json=payload,
        timeout=120,
    )
    response.raise_for_status()
    raw = response.json()
    choices = raw.get("choices", [])
    if not choices:
        return ""
    return (choices[0].get("message", {}).get("content", "") or "").strip()


def ensure_service_ready(service_base_url: str) -> dict[str, Any]:
    response = requests.get(f"{service_base_url.rstrip('/')}/health", timeout=30)
    response.raise_for_status()
    return response.json()


def start_new_run(
    service_base_url: str,
    exp_name: Optional[str] = None,
    request_timeout: int = 60,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if exp_name is not None and str(exp_name).strip():
        body["exp_name"] = str(exp_name).strip()
    response = requests.post(
        f"{service_base_url.rstrip('/')}/run/new",
        json=body,
        timeout=request_timeout,
    )
    response.raise_for_status()
    return response.json()


def _session_api_prefix(service_base_url: str, run_id: str, session_id: str) -> str:
    return f"{service_base_url.rstrip('/')}/run/{run_id}/session/{session_id}"


def run_single_trial(
    service_base_url: str,
    run_id: str,
    domain_for_api: str,
    task_id: str,
    trial: int,
    user_vllm_api_base: str,
    user_model_id: str,
    user_temperature: float,
    user_max_tokens_stack: int,
    user_max_tokens_nlg: int,
    poll_interval: float,
    max_loops: int,
    request_timeout: int,
    delete_after_done: bool,
) -> dict[str, Any]:
    base: Optional[str] = None
    create_resp = requests.post(
        f"{service_base_url.rstrip('/')}/session/create",
        json={
            "domain": domain_for_api,
            "task_id": task_id,
            "trial": trial,
            "run_id": run_id,
        },
        timeout=request_timeout,
    )
    create_resp.raise_for_status()
    session_id = create_resp.json()["session_id"]

    base = _session_api_prefix(service_base_url, run_id, session_id)

    result: dict[str, Any] = {
        "task_id": task_id,
        "trial": trial,
        "run_id": run_id,
        "session_id": session_id,
        "status": "UNKNOWN",
        "error": None,
        "loops": 0,
        "metrics": None,
    }

    try:
        for loop_idx in range(max_loops):
            result["loops"] = loop_idx + 1
            status_resp = requests.get(
                f"{base}/status",
                timeout=request_timeout,
            )
            status_resp.raise_for_status()
            status_data = status_resp.json()
            status = status_data["status"]

            if status == "WAIT_TASK_A":
                prompt_resp = requests.get(
                    f"{base}/prompt",
                    timeout=request_timeout,
                )
                prompt_resp.raise_for_status()
                prompt = prompt_resp.json()["prompt"]
                stack_ops_text = call_user_vllm(
                    api_base=user_vllm_api_base,
                    model_id=user_model_id,
                    messages=prompt,
                    temperature=user_temperature,
                    max_tokens=user_max_tokens_stack,
                )
                action_resp = requests.post(
                    f"{base}/action/stack",
                    json={"stack_ops_text": stack_ops_text},
                    timeout=request_timeout,
                )
                if action_resp.status_code >= 400:
                    detail = _format_http_error(action_resp)
                    raise RuntimeError(
                        f"action/stack failed: HTTP {action_resp.status_code}, detail={detail}"
                    )
                continue

            if status == "WAIT_TASK_B":
                prompt_resp = requests.get(
                    f"{base}/prompt",
                    timeout=request_timeout,
                )
                prompt_resp.raise_for_status()
                prompt = prompt_resp.json()["prompt"]
                nlg_text = call_user_vllm(
                    api_base=user_vllm_api_base,
                    model_id=user_model_id,
                    messages=prompt,
                    temperature=user_temperature,
                    max_tokens=user_max_tokens_nlg,
                )
                action_resp = requests.post(
                    f"{base}/action/nlg",
                    json={"nlg_text": nlg_text},
                    timeout=request_timeout,
                )
                if action_resp.status_code >= 400:
                    detail = _format_http_error(action_resp)
                    raise RuntimeError(
                        f"action/nlg failed: HTTP {action_resp.status_code}, detail={detail}"
                    )
                continue

            if status in {"AGENT_PROCESSING", "INIT"}:
                time.sleep(poll_interval)
                continue

            if status == "COMPLETED":
                result["status"] = status
                metrics_resp = requests.get(
                    f"{base}/metrics",
                    timeout=request_timeout,
                )
                if metrics_resp.status_code == 200:
                    result["metrics"] = metrics_resp.json()
                break

            if status == "ERROR":
                result["status"] = status
                result["error"] = status_data.get("error")
                break

            time.sleep(poll_interval)
        else:
            result["status"] = "TIMEOUT"
            result["error"] = f"Reached max_loops={max_loops}"
    except Exception as exc:
        result["status"] = "EXCEPTION"
        result["error"] = str(exc)
    finally:
        if delete_after_done and base is not None:
            requests.delete(
                base,
                timeout=request_timeout,
            )

    return result


def run_job_with_retry(
    service_base_url: str,
    run_id: str,
    domain_for_api: str,
    task_id: str,
    trial: int,
    user_vllm_api_base: str,
    user_model_id: str,
    user_temperature: float,
    user_max_tokens_stack: int,
    user_max_tokens_nlg: int,
    poll_interval: float,
    max_loops: int,
    request_timeout: int,
    max_retries: int,
    delete_after_done: bool,
) -> dict[str, Any]:
    attempts: list[dict[str, Any]] = []
    attempt_idx = 0
    while True:
        attempt_idx += 1
        result = run_single_trial(
            service_base_url=service_base_url,
            run_id=run_id,
            domain_for_api=domain_for_api,
            task_id=task_id,
            trial=trial,
            user_vllm_api_base=user_vllm_api_base,
            user_model_id=user_model_id,
            user_temperature=user_temperature,
            user_max_tokens_stack=user_max_tokens_stack,
            user_max_tokens_nlg=user_max_tokens_nlg,
            poll_interval=poll_interval,
            max_loops=max_loops,
            request_timeout=request_timeout,
            delete_after_done=delete_after_done,
        )
        attempts.append(result)
        if result["status"] == "COMPLETED":
            result["attempt_count"] = attempt_idx
            result["attempts"] = copy.deepcopy(attempts)
            return result
        if max_retries >= 0 and attempt_idx >= max_retries:
            result["attempt_count"] = attempt_idx
            result["attempts"] = copy.deepcopy(attempts)
            return result
        time.sleep(min(5.0 * attempt_idx, 20.0))


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Run all tasks in a domain via Session Manager with N parallel workers and M trials."
        )
    )
    parser.add_argument("--service-base-url", type=str, default="http://127.0.0.1:8010")
    parser.add_argument(
        "--exp-name",
        type=str,
        default=None,
        help="Optional exp_name passed to POST /run/new (defaults to server SESSION_EXP_NAME).",
    )
    parser.add_argument("--domain", type=str, required=True)
    parser.add_argument("--split", type=str, default="base")
    parser.add_argument("--user-vllm-api-base", type=str, default="http://127.0.0.1:8007/v1")
    parser.add_argument("--user-model-id", type=str, default=None)
    parser.add_argument("--num-trials", type=int, default=1)
    parser.add_argument("--num-workers", type=int, default=16)
    parser.add_argument("--task-limit", type=int, default=0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--poll-interval", type=float, default=0.5)
    parser.add_argument("--max-loops", type=int, default=300)
    parser.add_argument("--request-timeout", type=int, default=60)
    parser.add_argument("--max-retries", type=int, default=-1)
    parser.add_argument("--user-temperature", type=float, default=0.2)
    parser.add_argument(
        "--user-max-tokens-stack",
        type=int,
        default=4096,
        help="Max tokens for user model in stage 1 (stack_ops). Align with --user-llm-args in run_all_exp.sh.",
    )
    parser.add_argument(
        "--user-max-tokens-nlg",
        type=int,
        default=4096,
        help="Max tokens for user model in stage 2 (nlg). Align with --user-llm-args in run_all_exp.sh.",
    )
    parser.add_argument("--delete-session", action="store_true", default=True)
    parser.add_argument("--no-delete-session", dest="delete_session", action="store_false")
    parser.add_argument("--report-path", type=str, default="")
    args = parser.parse_args()

    health = ensure_service_ready(args.service_base_url)
    print(
        "Service health: "
        f"agent_backend={health.get('agent_backend')}, "
        f"agent_model_id={health.get('agent_model_id')}, "
        f"main_task_name={health.get('main_task_name')}"
    )
    run_info = start_new_run(
        args.service_base_url,
        exp_name=args.exp_name,
        request_timeout=args.request_timeout,
    )
    batch_run_id = run_info["run_id"]
    print(
        f"Batch run: run_id={batch_run_id}, run_name={run_info.get('run_name')}, "
        f"exp_name={run_info.get('exp_name')}"
    )
    user_model_id = resolve_user_model_id(args.user_vllm_api_base, args.user_model_id)

    task_set_name = args.domain
    task_split_name = args.split
    domain_for_api = (
        task_set_name if task_split_name == "base" else f"Base-{task_set_name}-{task_split_name}"
    )
    tasks = load_tasks(task_set_name=task_set_name, task_split_name=task_split_name)
    task_ids = [task.id for task in tasks]
    if args.task_limit > 0:
        task_ids = task_ids[: args.task_limit]
    jobs = [(task_id, trial) for trial in range(args.num_trials) for task_id in task_ids]

    total_jobs = len(jobs)
    print(
        f"Start running domain={args.domain}, split={args.split}, tasks={len(task_ids)}, "
        f"trials={args.num_trials}, workers={args.num_workers}, total_jobs={total_jobs}"
    )

    start_time = time.time()
    print_lock = Lock()
    done_counter = {"count": 0}
    results: list[dict[str, Any]] = []

    def _run(job: tuple[str, int]) -> dict[str, Any]:
        task_id, trial = job
        result = run_job_with_retry(
            service_base_url=args.service_base_url,
            run_id=batch_run_id,
            domain_for_api=domain_for_api,
            task_id=task_id,
            trial=trial,
            user_vllm_api_base=args.user_vllm_api_base,
            user_model_id=user_model_id,
            user_temperature=args.user_temperature,
            user_max_tokens_stack=args.user_max_tokens_stack,
            user_max_tokens_nlg=args.user_max_tokens_nlg,
            poll_interval=args.poll_interval,
            max_loops=args.max_loops,
            request_timeout=args.request_timeout,
            max_retries=args.max_retries,
            delete_after_done=args.delete_session,
        )
        with print_lock:
            done_counter["count"] += 1
            print(
                f"[{done_counter['count']}/{total_jobs}] task={task_id}, trial={trial}, "
                f"status={result['status']}, attempts={result.get('attempt_count', 1)}, "
                f"error={result.get('error')}"
            )
        return result

    with ThreadPoolExecutor(max_workers=args.num_workers) as executor:
        futures = [executor.submit(_run, job) for job in jobs]
        for future in as_completed(futures):
            results.append(future.result())

    completed = sum(1 for item in results if item["status"] == "COMPLETED")
    failed = [item for item in results if item["status"] != "COMPLETED"]
    elapsed = time.time() - start_time
    summary = {
        "total_jobs": total_jobs,
        "completed_jobs": completed,
        "failed_jobs": len(failed),
        "elapsed_seconds": elapsed,
        "completion_rate": (completed / total_jobs) if total_jobs > 0 else 0.0,
    }

    if args.report_path:
        output_path = Path(args.report_path)
    else:
        output_dir = DATA_DIR / "simulations" / "session_manager" / "batch_runs"
        output_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = f"{args.domain}_{args.split}".replace("/", "_")
        output_path = output_dir / f"{safe_name}_trials{args.num_trials}_{timestamp}.json"
    payload = {
        "created_at": datetime.now().isoformat(),
        "service_base_url": args.service_base_url,
        "run_id": batch_run_id,
        "run_name": run_info.get("run_name"),
        "exp_name": run_info.get("exp_name"),
        "domain": args.domain,
        "split": args.split,
        "task_set_name": task_set_name,
        "task_split_name": task_split_name,
        "num_workers": args.num_workers,
        "num_trials": args.num_trials,
        "num_tasks": len(task_ids),
        "user_vllm_api_base": args.user_vllm_api_base,
        "user_model_id": user_model_id,
        "summary": summary,
        "results": results,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as fp:
        json.dump(payload, fp, ensure_ascii=False, indent=2)

    print(
        f"Finished. total_jobs={total_jobs}, completed={completed}, failed={len(failed)}, "
        f"elapsed={elapsed:.2f}s"
    )
    print(f"Saved report: {output_path}")

    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
