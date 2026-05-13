import json
import multiprocessing
import random
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional
import sys
from loguru import logger

from tau2.agent.llm_agent import LLMAgent, LLMGTAgent, LLMReActAgent, LLMSoloAgent, LLMAAAgent
from tau2.data_model.simulation import (
    AgentInfo,
    Info,
    RewardInfo,
    Results,
    RunConfig,
    SimulationRun,
    TerminationReason,
    UserInfo,
)
from tau2.data_model.tasks import Task
from tau2.environment.environment import Environment, EnvironmentInfo
from tau2.environment.tool import Tool
from tau2.evaluator.evaluator import EvaluationType, evaluate_simulation
from tau2.gym.gym_agent import GymAgent
from tau2.metrics.agent_metrics import compute_metrics
from tau2.orchestrator.orchestrator import Orchestrator
from tau2.registry import RegistryInfo, registry
from tau2.user.user_simulator import DummyUser, UserSimulatorStateTracker, get_global_user_sim_guidelines
from tau2.user.non_cooperative import (
    augment_with_unavailable_service, 
    sample_persona, 
    check_tangential_response, 
    generate_complaint, 
    generate_tangential_utterance,
    check_impatience_triggers,
    generate_impatience_utterance,
    apply_cynical_style
)
from src.tau2.user.prompt_stack_user_simulator.user_simulator import PromptStackUserSimulator
from src.tau2.user.prompt_stack_user_simulator_v2.user_simulator import PromptStackUserSimulatorV2
from src.tau2.user.prompt_stack_user_simulator_v3.user_simulator import PromptStackUserSimulatorV3
from src.tau2.user.prompt_stack_user_simulator_tool_v0.user_simulator import PromptStackUserSimulatorToolV0
from src.tau2.user.prompt_stack_user_simulator_tool_v1.user_simulator import PromptStackUserSimulatorToolV1
from src.tau2.user.prompt_stack_user_simulator_tool_v2.user_simulator import PromptStackUserSimulatorToolV2
from tau2.utils.display import ConsoleDisplay, Text
from tau2.utils.pydantic_utils import get_pydantic_hash
from tau2.utils.utils import DATA_DIR, get_commit_hash, get_now, show_dict_diff


PAPER_MIX_MODE = 5


def _apply_caps_z0_overrides(
    llm_args_user: Optional[dict],
    *,
    caps_alpha: Optional[float] = None,
    caps_tau: Optional[float] = None,
    caps_gamma: Optional[float] = None,
    caps_sigma: Optional[float] = None,
) -> Optional[dict]:
    """Inject optional CAPS z0 overrides into user llm_args without mutating caller input."""
    z0_overrides = {
        "alpha": caps_alpha,
        "tau": caps_tau,
        "gamma": caps_gamma,
        "sigma": caps_sigma,
    }
    z0_overrides = {k: v for k, v in z0_overrides.items() if v is not None}
    if not z0_overrides:
        return llm_args_user

    merged_llm_args = dict(llm_args_user or {})
    caps_params = dict(merged_llm_args.get("caps_params") or {})
    z0 = dict(caps_params.get("z0") or {})
    z0.update(z0_overrides)
    caps_params["z0"] = z0
    merged_llm_args["caps_params"] = caps_params
    return merged_llm_args


def _normalize_non_cooperative(value: object) -> list[int]:
    """Normalize non_cooperative input to a list of ints with robust parsing."""
    if value is None:
        return [0]
    if isinstance(value, int):
        modes = [value]
    elif isinstance(value, str):
        raw = value.strip()
        if raw.startswith("[") and raw.endswith("]"):
            try:
                parsed = json.loads(raw)
                modes = parsed if isinstance(parsed, list) else [parsed]
            except Exception:
                modes = [raw]
        else:
            modes = [raw]
    elif isinstance(value, list):
        modes = value
    else:
        modes = [value]

    normalized: list[int] = []
    for item in modes:
        if isinstance(item, int):
            normalized.append(item)
        elif isinstance(item, str):
            if item.strip() == "":
                continue
            try:
                normalized.append(int(item))
            except Exception:
                raise ValueError(f"Invalid non_cooperative value: {item}")
        else:
            raise ValueError(f"Invalid non_cooperative value: {item}")

    allowed = {0, 1, 2, 3, 4, PAPER_MIX_MODE}
    normalized = [x for x in normalized if x in allowed]
    # Remove duplicates while preserving order
    seen = set()
    normalized = [x for x in normalized if not (x in seen or seen.add(x))]
    if len(normalized) == 0:
        normalized = [0]
    if 0 in normalized and len(normalized) > 1:
        normalized = [x for x in normalized if x != 0]
    if PAPER_MIX_MODE in normalized and len(normalized) > 1:
        raise ValueError("paper_mix mode (5) must be used alone")
    return normalized


def _format_non_cooperative_modes(non_cooperative: list[int]) -> str:
    normalized = _normalize_non_cooperative(non_cooperative)
    if normalized == [PAPER_MIX_MODE]:
        return "paper_mix"
    return "-".join(str(x) for x in normalized)


def _resolve_non_cooperative_for_episode(
    non_cooperative: list[int],
    seed: Optional[int],
    episode_key: Optional[str] = None,
) -> list[int]:
    normalized = _normalize_non_cooperative(non_cooperative)
    if normalized != [PAPER_MIX_MODE]:
        return normalized

    rng_seed = f"paper_mix::{seed}::{episode_key or ''}"
    rng = random.Random(rng_seed)
    resolved: list[int] = []
    if rng.random() < 0.5:
        resolved.append(1)
    resolved.append(rng.choice([2, 3, 4]))
    return resolved


def _augment_task_with_non_cooperative(task: Task, tools: list[Tool], non_cooperative: list[int]) -> Task:
    normalized = _normalize_non_cooperative(non_cooperative)
    if 1 not in normalized:
        return task

    new_task = task.model_copy(deep=True)
    instructions = new_task.user_scenario.instructions
    instructions = augment_with_unavailable_service(
        user_instructions=instructions,
        agent_tools=tools,
    )
    new_task.user_scenario.instructions = instructions
    return new_task


def get_options() -> RegistryInfo:
    """
    Returns options for the simulator.
    """
    return registry.get_info()


def get_environment_info(
    domain_name: str, include_tool_info: bool = False
) -> EnvironmentInfo:
    """Get information about the environment for a registered Domain"""
    global registry
    env_constructor = registry.get_env_constructor(domain_name)
    return env_constructor().get_info(include_tool_info=include_tool_info)


def load_task_splits(task_set_name: str) -> Optional[dict[str, list[str]]]:
    """
    Loads the task splits for the given domain.
    """
    global registry
    task_split_loader = registry.get_task_splits_loader(task_set_name)
    if task_split_loader is None:
        return None
    return task_split_loader()


def load_tasks(task_set_name: str, task_split_name: Optional[str] = None) -> list[Task]:
    """
    Loads the tasks for the given domain.
    """
    global registry
    task_loader = registry.get_tasks_loader(task_set_name)
    tasks = task_loader(task_split_name=task_split_name)
    return tasks


def get_tasks(
    task_set_name: str,
    task_split_name: Optional[str] = None,
    task_ids: Optional[list[str]] = None,
    num_tasks: Optional[int] = None,
) -> list[Task]:
    """
    Loads the tasks for the given domain.
    """
    if task_ids is None:
        tasks = load_tasks(task_set_name=task_set_name, task_split_name=task_split_name)
    else:
        tasks = [
            task
            for task in load_tasks(
                task_set_name=task_set_name, task_split_name=task_split_name
            )
            if task.id in task_ids
        ]
    if task_ids is not None and len(tasks) != len(task_ids):
        missing_tasks = set(task_ids) - set([task.id for task in tasks])
        raise ValueError(
            f"Not all tasks were found for task set {task_set_name} - {task_split_name}: {missing_tasks}"
        )
    if num_tasks is not None:
        tasks = tasks[:num_tasks]
    return tasks


def make_run_name(config: RunConfig) -> str:
    """
    Make a run name from the run config
    """
    clean_llm_agent_name = [x for x in config.llm_agent.split("/") if x][-1]
    agent_name = f"{config.agent}_{clean_llm_agent_name}"

    clean_llm_user_name = [x for x in config.llm_user.split("/") if x][-1]
    user_name = f"{config.user}_{clean_llm_user_name}"

    non_cooperative = _normalize_non_cooperative(config.non_cooperative)
    if any(mode > 0 for mode in non_cooperative):
        modes_str = _format_non_cooperative_modes(non_cooperative)
        user_name = f"{user_name}_non_cooperative_{modes_str}"

    return f"{get_now()}_{config.domain}_{agent_name}_{user_name}"


def run_domain(config: RunConfig) -> Results:
    """
    Run simulations for a domain
    """
    config.validate()
    config.non_cooperative = _normalize_non_cooperative(config.non_cooperative)
    ConsoleDisplay.display_run_config(config)
    if config.task_set_name is None:
        task_set_name = config.domain
    else:
        task_set_name = config.task_set_name
    tasks = get_tasks(
        task_set_name=task_set_name,
        task_split_name=config.task_split_name,
        task_ids=config.task_ids,
        num_tasks=config.num_tasks,
    )
    logger.info(f"Loaded {len(tasks)} tasks for domain {config.domain}")
    
    if "gt" in config.agent:
        total_num_tasks = len(tasks)
        tasks = [task for task in tasks if LLMGTAgent.check_valid_task(task)]
        num_tasks = len(tasks)
        console_text = Text(
            text=f"Running {num_tasks} out of {total_num_tasks} tasks for GT agent.",
            style="bold green",
        )
        ConsoleDisplay.console.print(console_text)
    if "solo" in config.agent:
        total_num_tasks = len(tasks)
        tasks = [task for task in tasks if LLMSoloAgent.check_valid_task(task)]
        num_tasks = len(tasks)
        console_text = Text(
            text=f"Running {num_tasks} out of {total_num_tasks} tasks for solo agent.",
            style="bold green",
        )
        ConsoleDisplay.console.print(console_text)

    num_trials = config.num_trials
    save_to = config.save_to
    if save_to is None:
        save_to = make_run_name(config)
    save_to = DATA_DIR / "simulations" / f"{save_to}.json"
    llm_args_user = _apply_caps_z0_overrides(
        config.llm_args_user,
        caps_alpha=config.caps_alpha,
        caps_tau=config.caps_tau,
        caps_gamma=config.caps_gamma,
        caps_sigma=config.caps_sigma,
    )
    simulation_results = run_tasks(
        domain=config.domain,
        tasks=tasks,
        agent=config.agent,
        user=config.user,
        llm_agent=config.llm_agent,
        llm_args_agent=config.llm_args_agent,
        llm_user=config.llm_user,
        llm_args_user=llm_args_user,
        num_trials=num_trials,
        max_steps=config.max_steps,
        max_errors=config.max_errors,
        save_to=save_to,
        console_display=True,
        evaluation_type=EvaluationType.ALL,
        max_concurrency=config.max_concurrency,
        seed=config.seed,
        log_level=config.log_level,
        enforce_communication_protocol=config.enforce_communication_protocol,
        non_cooperative=config.non_cooperative,
    )
    metrics = compute_metrics(simulation_results)
    ConsoleDisplay.display_agent_metrics(metrics)

    return simulation_results


def run_tasks(
    domain: str,
    tasks: list[Task],
    agent: str,
    user: str,
    llm_agent: Optional[str] = None,
    llm_args_agent: Optional[dict] = None,
    llm_user: Optional[str] = None,
    llm_args_user: Optional[dict] = None,
    num_trials: int = 1,
    max_steps: int = 100,
    max_errors: int = 10,
    save_to: Optional[str | Path] = None,
    console_display: bool = True,
    evaluation_type: EvaluationType = EvaluationType.ALL,
    max_concurrency: int = 1,
    seed: Optional[int] = 300,
    log_level: Optional[str] = "INFO",
    enforce_communication_protocol: bool = False,
    non_cooperative: list[int] = [0],
) -> Results:
    """
    Runs tasks for a given domain.
    If llm_as_judge is True, the LLM will be used to annotate the simulation run.
    Calculates the reward for the simulation run.
    Args:
        domain (str): The domain to run the simulation on.
        tasks (list[Task]): The tasks to run.
        agent (str): The agent to run the simulation on.
        user (str): The user to run the simulation on.
        llm_agent (str): The model to use for the agent.
        llm_args_agent (dict): The arguments to pass to the LLM for the agent.
        llm_user (str): The model to use for the user.
        llm_args_user (dict): The arguments to pass to the LLM for the user.
        max_steps (int): The maximum number of steps to run the simulation.
        max_errors (int): The maximum number of errors to allow in the simulation.
        save_to (str | Path): The path to json file where to save the simulation results. If the file already exists, it will try to resume the run.
        evaluation_type (EvaluationType): The type of evaluation to use.
        max_concurrency (int): The maximum number of concurrent simulations to run.
        seed (int): The seed to use for the simulation.
        log_level (str): The log level to use.
        enforce_communication_protocol (bool): Whether to enforce communication protocol rules.
        non_cooperative (int): The non-cooperative mode. 0: None, 1: Unavailable Service, 2: Tangential, 3: Impatience, 4: Incomplete Utterances, 5: paper_mix.
    Returns:
        The simulation results and the annotations (if llm_review is True).
    """
    if isinstance(save_to, str):
        save_to = Path(save_to)
    non_cooperative = _normalize_non_cooperative(non_cooperative)
    # Set log level from config
    logger.remove()
    logger.add(lambda msg: print(msg), level=log_level)
    #logger.add(sys.stderr, level="DEBUG", filter=lambda record: record["level"].name == "DEBUG")

    if len(tasks) == 0:
        raise ValueError("No tasks to run")
    if num_trials <= 0:
        raise ValueError("Number of trials must be greater than 0")
    if max_steps <= 0:
        raise ValueError("Max steps must be greater than 0")
    if max_errors <= 0:
        raise ValueError("Max errors must be greater than 0")

    random.seed(seed)

    seeds = [random.randint(0, 1000000) for _ in range(num_trials)]
    if "seed" in llm_args_agent:
        logger.warning("Each trial will modify the seed for the agent")

    if "seed" in llm_args_user:
        logger.warning("Each trial will modify the seed for the user")

    # If non_cooperative is set, augment tasks based on the selected mode
    if any(mode > 0 for mode in non_cooperative):
        logger.info(f"Applying non-cooperative behaviors {non_cooperative} to tasks...")
        
        # Get environment to access tools (needed for mode 1)
        env_constructor = registry.get_env_constructor(domain)
        temp_env = env_constructor() 
        tools = temp_env.get_tools()
        
        # Function to augment a single task
        def _augment_task(t: Task) -> Task:
            new_task = t.model_copy(deep=True)
            instructions = new_task.user_scenario.instructions
            
            if 1 in non_cooperative: # Unavailable Service
                instructions = augment_with_unavailable_service(
                    user_instructions=instructions,
                    agent_tools=tools
                )
            # Mode 2 (Tangential) doesn't modify instructions directly, 
            # it modifies UserSimulator behavior dynamically.
            # But we might want to tag the task if needed.
            
            new_task.user_scenario.instructions = instructions
            return new_task

        # Run augmentation in parallel as it involves LLM calls
        if 1 in non_cooperative:
            with ThreadPoolExecutor(max_workers=max_concurrency) as executor:
                tasks = list(executor.map(_augment_task, tasks))
            logger.info("Tasks augmented successfully.")

    lock = multiprocessing.Lock()

    info = get_info(
        domain=domain,
        agent=agent,
        user=user,
        llm_agent=llm_agent,
        llm_args_agent=llm_args_agent,
        llm_user=llm_user,
        llm_args_user=llm_args_user,
        num_trials=num_trials,
        max_steps=max_steps,
        max_errors=max_errors,
        seed=seed,
        non_cooperative=non_cooperative, # Pass this
    )
    simulation_results = Results(
        info=info,
        tasks=tasks,
        simulations=[],
    )
    done_runs = set()
    if save_to is not None:
        # If save_to already exists, check if the user wants to resume the run.
        if save_to.exists():
            # response = (
            #     ConsoleDisplay.console.input(
            #         "[yellow]File [bold]{}[/bold] already exists. Do you want to resume the run? (y/n)[/yellow] ".format(
            #             save_to
            #         )
            #     )
            #     .lower()
            #     .strip()
            # )
            # if response != "y":
            #     raise FileExistsError(
            #         f"File {save_to} already exists. Please delete it or use a different save_to name."
            #     )
            with open(save_to, "r") as fp:
                prev_simulation_results = Results.model_validate_json(fp.read())
                # Check if the run config has changed
                if get_pydantic_hash(prev_simulation_results.info) != get_pydantic_hash(
                    simulation_results.info
                ):
                    diff = show_dict_diff(
                        prev_simulation_results.info.model_dump(),
                        simulation_results.info.model_dump(),
                    )
                    ConsoleDisplay.console.print(
                        f"The run config has changed.\n\n{diff}\n\nResuming the run"
                    )
                    # response = (
                    #     ConsoleDisplay.console.input(
                    #         "[yellow]File [bold]{}[/bold] already exists. Do you want to resume the run? (y/n)[/yellow] ".format(
                    #             save_to
                    #         )
                    #     )
                    #     .lower()
                    #     .strip()
                    # )
                    # if response != "y":
                    #     raise ValueError(
                    #         "The run config has changed. Please delete the existing file or use a different save_to name."
                    #     )
                # Check if the task set has changed
                if not all(
                    get_pydantic_hash(task) == get_pydantic_hash(prev_task)
                    for task, prev_task in zip(
                        sorted(simulation_results.tasks, key=lambda x: x.id),
                        sorted(prev_simulation_results.tasks, key=lambda x: x.id),
                    )
                ):
                    raise ValueError(
                        "The task set has changed. Please delete the existing file or use a different save_to name."
                    )
                # Check which of the runs have already been done
                done_runs = set(
                    [
                        (sim.trial, sim.task_id, sim.seed)
                        for sim in prev_simulation_results.simulations
                    ]
                )
                simulation_results = prev_simulation_results
                console_text = Text(
                    text=f"Resuming run from {len(done_runs)} runs. {len(tasks) * num_trials - len(done_runs)} runs remaining.",
                    style="bold yellow",
                )
                ConsoleDisplay.console.print(console_text)
        # Create new save file
        else:
            # Check if save_to exists and create parent directories if needed
            if not save_to.parent.exists():
                save_to.parent.mkdir(parents=True, exist_ok=True)
            logger.info(f"Saving simulation batch to {save_to}")
            with open(save_to, "w") as fp:
                fp.write(simulation_results.model_dump_json(indent=2))

    def _save(simulation: SimulationRun):
        if save_to is None:
            return
        with lock:
            with open(save_to, "r") as fp:
                ckpt = json.load(fp)
            ckpt["simulations"].append(simulation.model_dump())
            with open(save_to, "w") as fp:
                json.dump(ckpt, fp, indent=2)

    def _run(task: Task, trial: int, seed: int, progress_str: str) -> SimulationRun:
        console_text = Text(
            text=f"{progress_str}. Running task {task.id}, trial {trial + 1}",
            style="bold green",
        )
        ConsoleDisplay.console.print(console_text)
        try:
            simulation = run_task(
                domain=domain,
                task=task,
                agent=agent,
                user=user,
                llm_agent=llm_agent,
                llm_args_agent=llm_args_agent,
                llm_user=llm_user,
                llm_args_user=llm_args_user,
                max_steps=max_steps,
                max_errors=max_errors,
                evaluation_type=evaluation_type,
                seed=seed,
                enforce_communication_protocol=enforce_communication_protocol,
                non_cooperative=non_cooperative,
            )
            simulation.trial = trial
            if console_display:
                ConsoleDisplay.display_simulation(simulation, show_details=False)
            _save(simulation)
        except Exception as e:
            logger.exception(f"Error running task {task.id}, trial {trial}: {e}")
            end_time = get_now()
            error_text = str(e)
            termination_reason = (
                TerminationReason.USER_ERROR
                if "user" in error_text.lower()
                else TerminationReason.AGENT_ERROR
            )
            simulation = SimulationRun(
                id=f"failed_{task.id}_{trial}_{seed}",
                task_id=task.id,
                start_time=end_time,
                end_time=end_time,
                duration=0.0,
                termination_reason=termination_reason,
                agent_cost=0.0,
                user_cost=0.0,
                reward_info=RewardInfo(
                    reward=0.0,
                    info={
                        "error": error_text,
                        "progress": progress_str,
                    },
                ),
                messages=[],
                trial=trial,
                seed=seed,
                non_cooperative_resolved=_resolve_non_cooperative_for_episode(
                    non_cooperative,
                    seed,
                    episode_key=str(task.id),
                ),
            )
            if console_display:
                ConsoleDisplay.display_simulation(simulation, show_details=False)
            _save(simulation)
        return simulation

    args = []
    for trial in range(num_trials):
        for i, task in enumerate(tasks):
            if (trial, task.id, seeds[trial]) in done_runs:
                console_text = Text(
                    text=f"Skipping task {task.id}, trial {trial} because it has already been run.",
                    style="bold yellow",
                )
                ConsoleDisplay.console.print(console_text)
                continue
            progress_str = f"{i}/{len(tasks)} (trial {trial + 1}/{num_trials})"
            args.append((task, trial, seeds[trial], progress_str))

    if len(args) == 0:
        ConsoleDisplay.console.print(
            "\n[bold yellow]No pending simulations to run.[/bold yellow]"
        )
        return simulation_results
    with ThreadPoolExecutor(max_workers=max_concurrency) as executor:
        res = list(executor.map(_run, *zip(*args)))
        simulation_results.simulations.extend(res)
    ConsoleDisplay.console.print(
        "\n? [bold green]Successfully completed all simulations![/bold green]\n"
        "To review the simulations, run: [bold blue]tau2 view[/bold blue]"
    )
    return simulation_results


def run_task(
    domain: str,
    task: Task,
    agent: str,
    user: str,
    llm_agent: Optional[str] = None,
    llm_args_agent: Optional[dict] = None,
    llm_user: Optional[str] = None,
    llm_args_user: Optional[dict] = None,
    max_steps: int = 100,
    max_errors: int = 10,
    evaluation_type: EvaluationType = EvaluationType.ALL,
    seed: Optional[int] = None,
    enforce_communication_protocol: bool = False,
    non_cooperative: list[int] = [0],
) -> SimulationRun:
    """
    Runs tasks for a given domain.
     If llm_as_judge is True, the LLM will be used to annotate the simulation run.
     Calculates the reward for the simulation run.
     Args:
         domain (str): The domain to run the simulation on.
         task (Task): The task to run.
         agent (str): The agent to run the simulation on.
         user (str): The user to run the simulation on.
         llm_agent (str): The model to use for the agent.
         llm_args_agent (dict): The arguments to pass to the LLM for the agent.
         llm_user (str): The model to use for the user.
         llm_args_user (dict): The arguments to pass to the LLM for the user.
         max_steps (int): The maximum number of steps to run the simulation.
         max_errors (int): The maximum number of errors to allow in the simulation.
         evaluation_type (EvaluationType): The type of evaluation to use.
         seed (int): The seed to use for the simulation.
         enforce_communication_protocol (bool): Whether to enforce communication protocol rules.
     Returns:
         The simulation run.
    """

    requested_non_cooperative = _normalize_non_cooperative(non_cooperative)
    resolved_non_cooperative = _resolve_non_cooperative_for_episode(
        requested_non_cooperative,
        seed,
        episode_key=str(task.id),
    )
    if requested_non_cooperative == [PAPER_MIX_MODE]:
        logger.info(
            f"Resolved paper_mix for task {task.id}, trial seed {seed}: {resolved_non_cooperative}"
        )
    non_cooperative = resolved_non_cooperative
    if max_steps <= 0:
        raise ValueError("Max steps must be greater than 0")
    if max_errors <= 0:
        raise ValueError("Max errors must be greater than 0")
    global registry
    logger.info(
        f"STARTING SIMULATION: Domain: {domain}, Task: {task.id}, Agent: {agent}, User: {user}"
    )
    environment_constructor = registry.get_env_constructor(domain)
    environment = environment_constructor()
    AgentConstructor = registry.get_agent_constructor(agent)

    # Standard non-cooperative task augmentation is handled in run_tasks.
    # paper_mix may still sample unavailable-service per episode, so we resolve that here.
    task_for_sim = task
    if requested_non_cooperative == [PAPER_MIX_MODE] and 1 in resolved_non_cooperative:
        environment_for_tools = environment_constructor()
        task_for_sim = _augment_task_with_non_cooperative(task, environment_for_tools.get_tools(), resolved_non_cooperative)

    solo_mode = False
    if issubclass(AgentConstructor, LLMAgent):
        agent = AgentConstructor(
            tools=environment.get_tools(),
            domain_policy=environment.get_policy(),
            llm=llm_agent,
            llm_args=llm_args_agent,
        )
    elif issubclass(AgentConstructor, LLMReActAgent):
        agent = AgentConstructor(
            tools=environment.get_tools(),
            domain_policy=environment.get_policy(),
            llm=llm_agent,
            llm_args=llm_args_agent,
        )
    elif issubclass(AgentConstructor, LLMGTAgent):
        agent = AgentConstructor(
            tools=environment.get_tools(),
            domain_policy=environment.get_policy(),
            llm=llm_agent,
            llm_args=llm_args_agent,
            task=task_for_sim,
        )
    elif issubclass(AgentConstructor, LLMSoloAgent):
        solo_mode = True
        environment: Environment = environment_constructor(solo_mode=True)
        user_tools = environment.get_user_tools() if environment.user_tools else []
        agent = AgentConstructor(
            tools=environment.get_tools() + user_tools,
            domain_policy=environment.get_policy(),
            llm=llm_agent,
            llm_args=llm_args_agent,
            task=task_for_sim,
        )
    elif issubclass(AgentConstructor, LLMAAAgent):
        agent = AgentConstructor(
            tools=environment.get_tools(),
            domain_policy=environment.get_policy(),
            llm=llm_agent,
            llm_args=llm_args_agent,
            task=task_for_sim,
        )
    elif issubclass(AgentConstructor, GymAgent):
        agent = AgentConstructor(
            tools=environment.get_tools(),
            domain_policy=environment.get_policy(),
        )
    else:
        raise ValueError(
            f"Unknown agent type: {AgentConstructor}. Should be LLMAgent or LLMSoloAgent"
        )
    try:
        user_tools = environment.get_user_tools()
    except Exception:
        user_tools = None

    UserConstructor = registry.get_user_constructor(user)
    if issubclass(UserConstructor, DummyUser):
        assert isinstance(
            agent, LLMSoloAgent
        ), "Dummy user can only be used with solo agent"
    elif issubclass(UserConstructor, UserSimulatorStateTracker):
        user = UserConstructor(
            tools=user_tools,
            instructions=str(task_for_sim.user_scenario),
            user_llm=llm_user,
            user_llm_args=llm_args_user,
            state_llm=llm_user,
            state_llm_args=llm_args_user,
            non_cooperative_type=non_cooperative, # Pass non_cooperative type
        ) 
    elif issubclass(UserConstructor, PromptStackUserSimulator) \
        or issubclass(UserConstructor, PromptStackUserSimulatorV2):
        user = UserConstructor(
            tools=user_tools,
            instructions=str(task_for_sim.user_scenario),
            user_goal_state=task_for_sim.user_scenario.user_goal_state,
            user_llm=llm_user,
            user_llm_args=llm_args_user,
            non_cooperative_type=non_cooperative, # Pass non_cooperative type
        )
    elif issubclass(UserConstructor, PromptStackUserSimulatorV3) \
        or issubclass(UserConstructor, PromptStackUserSimulatorToolV0) \
        or issubclass(UserConstructor, PromptStackUserSimulatorToolV1) \
        or issubclass(UserConstructor, PromptStackUserSimulatorToolV2):
        user = UserConstructor(
            tools=user_tools,
            instructions=str(task_for_sim.user_scenario),
            user_goal_state=task_for_sim.user_scenario.user_goal_state_v1,
            user_llm=llm_user,
            user_llm_args=llm_args_user,
            non_cooperative_type=non_cooperative, # Pass non_cooperative type
        )
    else:       
        user = UserConstructor(
            tools=user_tools,
            instructions=str(task_for_sim.user_scenario),
            llm=llm_user,
            llm_args=llm_args_user,
            non_cooperative_type=non_cooperative, # Pass non_cooperative type
        )

    orchestrator = Orchestrator(
        domain=domain,
        agent=agent,
        user=user,
        environment=environment,
        task=task_for_sim,
        max_steps=max_steps,
        max_errors=max_errors,
        seed=seed,
        solo_mode=solo_mode,
        validate_communication=enforce_communication_protocol,
    )
    simulation = orchestrator.run()

    reward_info = evaluate_simulation(
        domain=domain,
        task=task_for_sim,
        simulation=simulation,
        evaluation_type=evaluation_type,
        solo_mode=solo_mode,
    )

    simulation.reward_info = reward_info
    simulation.non_cooperative_resolved = resolved_non_cooperative

    logger.info(
        f"FINISHED SIMULATION: Domain: {domain}, Task: {task.id}, Agent: {agent.__class__.__name__}, User: {user.__class__.__name__}. Reward: {reward_info.reward}"
    )
    return simulation


def get_info(
    domain: str,
    agent: str,
    user: str,
    llm_agent: Optional[str] = None,
    llm_args_agent: Optional[dict] = None,
    llm_user: Optional[str] = None,
    llm_args_user: Optional[dict] = None,
    num_trials: int = 1,
    max_steps: int = 100,
    max_errors: int = 10,
    seed: Optional[int] = None,
    non_cooperative: list[int] = [0],
) -> Info:
    non_cooperative = _normalize_non_cooperative(non_cooperative)
    user_info = UserInfo(
        implementation=user,
        llm=llm_user,
        llm_args=llm_args_user,
        global_simulation_guidelines=get_global_user_sim_guidelines(),
        non_cooperative=non_cooperative,
    )
    agent_info = AgentInfo(
        implementation=agent,
        llm=llm_agent,
        llm_args=llm_args_agent,
    )
    environment_info = get_environment_info(
        domain, include_tool_info=False
    )  # NOTE: Not saving tool info to avoid clutter.
    return Info(
        git_commit=get_commit_hash(),
        num_trials=num_trials,
        max_steps=max_steps,
        max_errors=max_errors,
        user_info=user_info,
        agent_info=agent_info,
        environment_info=environment_info,
        seed=seed,
    )

