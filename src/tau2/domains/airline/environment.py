# Copyright Sierra
import json
from pathlib import Path
from typing import Optional
from loguru import logger
import os

from tau2.data_model.tasks import Task
from tau2.domains.airline.data_model import FlightDB
from tau2.domains.airline.tools import AirlineTools
from tau2.domains.airline.utils import (
    AIRLINE_DB_PATH,
    AIRLINE_POLICY_PATH,
    AIRLINE_TASK_SET_PATH,
    AIRLINE_USER_GOALS_PATH
)
from tau2.environment.environment import Environment
from tau2.utils import load_file


def get_environment(
    db: Optional[FlightDB] = None,
    solo_mode: bool = False,
) -> Environment:
    if solo_mode:
        raise ValueError("Airline domain does not support solo mode")
    if db is None:
        db = FlightDB.load(AIRLINE_DB_PATH)
    tools = AirlineTools(db)
    with open(AIRLINE_POLICY_PATH, "r") as fp:
        policy = fp.read()
    return Environment(
        domain_name="airline",
        policy=policy,
        tools=tools,
    )


def get_tasks(task_split_name: Optional[str] = "base") -> list[Task]:
    tasks = load_file(AIRLINE_TASK_SET_PATH)
    logger.info(f"Total tasks loaded from {AIRLINE_TASK_SET_PATH}: {len(tasks)}")
    tasks = [Task.model_validate(task) for task in tasks]
    
    if os.path.exists(AIRLINE_USER_GOALS_PATH):
        tasks_user_goals = load_file(AIRLINE_USER_GOALS_PATH)
        logger.info(f"Total user goals loaded from {AIRLINE_USER_GOALS_PATH}: {len(tasks_user_goals)}")
        for task in tasks:
            if task.id in tasks_user_goals:
                task.user_scenario.user_goal_state = tasks_user_goals[task.id]
            else:
                raise Exception(f"User goal for task id {task.id} not found in {AIRLINE_USER_GOALS_PATH}")
    else:
        logger.warning(f"User goals file {AIRLINE_USER_GOALS_PATH} does not exist. Skipping user goal assignment.")
    logger.info(f"Total tasks after validation: {len(tasks)}")
    if task_split_name is None:
        return tasks
    task_splits = get_tasks_split()
    if task_split_name not in task_splits:
        raise ValueError(
            f"Invalid task split name: {task_split_name}. Valid splits are: {task_splits.keys()}"
        )
    return [task for task in tasks if task.id in task_splits[task_split_name]]


def get_tasks_split() -> dict[str, list[str]]:
    split_file = (
        Path(AIRLINE_TASK_SET_PATH).parent
        / f"split_{Path(AIRLINE_TASK_SET_PATH).stem}.json"
    )
    return load_file(split_file)
