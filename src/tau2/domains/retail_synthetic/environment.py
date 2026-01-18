# Copyright Sierra
import json
from pathlib import Path
from typing import Optional
from loguru import logger
import os

from tau2.data_model.tasks import Task
from tau2.domains.retail_synthetic.data_model import RetailDB
from tau2.domains.retail_synthetic.tools import RetailTools
from tau2.domains.retail_synthetic.utils import (
    RETAIL_DB_PATH,
    RETAIL_POLICY_PATH,
    RETAIL_TASK_SET_PATH,
    RETAIL_USER_GOALS_PATH,
    RETAIL_USER_GOALS_V1_PATH
)
from tau2.environment.environment import Environment
from tau2.utils import load_file


def get_environment(
    db: Optional[RetailDB] = None,
    solo_mode: bool = False,
) -> Environment:
    if solo_mode:
        raise ValueError("Retail domain does not support solo mode")
    if db is None:
        db = RetailDB.load(RETAIL_DB_PATH)
    tools = RetailTools(db)
    with open(RETAIL_POLICY_PATH, "r") as fp:
        policy = fp.read()
    return Environment(
        domain_name="retail_synthetic",
        policy=policy,
        tools=tools,
    )


def get_tasks(task_split_name: Optional[str] = "base") -> list[Task]:
    tasks = load_file(RETAIL_TASK_SET_PATH)
    logger.info(f"Total tasks loaded from {RETAIL_TASK_SET_PATH}: {len(tasks)}")
    tasks = [Task.model_validate(task) for task in tasks]
    
    if os.path.exists(RETAIL_USER_GOALS_PATH):
        tasks_user_goals = load_file(RETAIL_USER_GOALS_PATH)
        logger.info(f"Total user goals loaded from {RETAIL_USER_GOALS_PATH}: {len(tasks_user_goals)}")
        for task in tasks:
            if task.id in tasks_user_goals:
                task.user_scenario.user_goal_state = tasks_user_goals[task.id]
            else:
                raise Exception(f"User goal for task id {task.id} not found in {RETAIL_USER_GOALS_PATH}")
    else:
        logger.warning(f"User goals file {RETAIL_USER_GOALS_PATH} does not exist. Skipping user goal assignment.")
        
    if os.path.exists(RETAIL_USER_GOALS_V1_PATH):
        tasks_user_goals = load_file(RETAIL_USER_GOALS_V1_PATH)
        logger.info(f"Total user goals v1 loaded from {RETAIL_USER_GOALS_V1_PATH}: {len(tasks_user_goals)}")
        for task in tasks:
            if task.id in tasks_user_goals:
                task.user_scenario.user_goal_state_v1 = tasks_user_goals[task.id]
            else:
                raise Exception(f"User goal v1 for task id {task.id} not found in {RETAIL_USER_GOALS_V1_PATH}")
    else:
        logger.warning(f"User goals v1 file {RETAIL_USER_GOALS_V1_PATH} does not exist. Skipping user goal assignment.")


    logger.info(f"Total tasks after validation: {len(tasks)}")
    if task_split_name is None or task_split_name == "base":
        logger.info("No task split name provided, returning all tasks.")
        return tasks
    task_splits = get_tasks_split()
    if task_split_name not in task_splits:
        raise ValueError(
            f"Invalid task split name: {task_split_name}. Valid splits are: {task_splits.keys()}"
        )
    tasks = [task for task in tasks if task.id in task_splits[task_split_name]]
    logger.info(f"Total tasks after applying split '{task_split_name}': {len(tasks)}")
    return tasks


def get_tasks_split() -> dict[str, list[str]]:
    split_file = (
        Path(RETAIL_TASK_SET_PATH).parent
        / f"split_{Path(RETAIL_TASK_SET_PATH).stem}.json"
    )
    return load_file(split_file)
