#!/usr/bin/env python3
import csv
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Optional

from rich.prompt import IntPrompt, Prompt
from rich.text import Text
import re
from rich.console import Console
from rich.panel import Panel
from tau2.data_model.simulation import Results
from tau2.metrics.agent_metrics import compute_metrics, is_successful,is_abstained
from tau2.utils.display import ConsoleDisplay, MarkdownDisplay
from tau2.utils.utils import DATA_DIR


def get_available_simulations(sim_dir: Optional[Path] = None):
    """Get list of available simulation result files."""
    if sim_dir is None:
        sim_dir = Path(DATA_DIR) / "simulations"

    if not sim_dir.exists():
        return []

    return sorted([f for f in sim_dir.glob("*.json")])


# def display_simulation_list(
#     results: Results, only_show_failed: bool = False, only_show_all_failed: bool = False
# ):
#     """Display a numbered list of simulations with basic info."""
#     ConsoleDisplay.console.print("\n[bold blue]Available Simulations:[/]")

#     # calculate number of successful and total trials for each task
#     num_success = defaultdict(int)
#     for sim in results.simulations:
#         if is_successful(sim.reward_info.reward):
#             num_success[sim.task_id] += 1

#     for i, sim in enumerate(results.simulations, 1):
#         reward = sim.reward_info.reward if sim.reward_info else None

#         # filter out simulations based on the flags
#         if only_show_failed:
#             if is_successful(reward):
#                 continue
#         if only_show_all_failed:
#             if num_success[sim.task_id] > 0:
#                 continue

#         reward_str = "✅" if is_successful(reward) else "❌"
#         db_match = "N/A"
#         if sim.reward_info and sim.reward_info.db_check:
#             db_match = "YES" if sim.reward_info.db_check.db_match else "NO"

#         # Create text with task ID
#         task_text = Text()
#         task_text.append(f"{i}.", style="cyan")
#         task_text.append(" Task: ")
#         task_text.append(sim.task_id)  # This will display square brackets correctly
#         task_text.append(
#             f" | Trial: {sim.trial} | Reward: {reward_str} | Duration: {sim.duration:.2f}s | DB Match: {db_match} | "
#         )

#         ConsoleDisplay.console.print(task_text)

#     if only_show_all_failed:
#         num_all_failed = len([1 for v in num_success.values() if v == 0])
#         ConsoleDisplay.console.print(f"Total number of failed trials: {num_all_failed}")

def display_simulation_list(
    results: Results, only_show_failed: bool = False, only_show_all_failed: bool = False
):
    """Display a numbered list of simulations with basic info."""
    ConsoleDisplay.console.print("\n[bold blue]Available Simulations:[/]")

    # calculate number of successful and total trials for each task
    num_success = defaultdict(int)
    num_abstained = defaultdict(int)
    for sim in results.simulations:
        reward_val = sim.reward_info.reward if sim.reward_info else None
        if is_successful(reward_val):
            num_success[sim.task_id] += 1
        elif is_abstained(sim.termination_reason):
            num_abstained[sim.task_id] += 1

    for i, sim in enumerate(results.simulations, 1):
        reward = sim.reward_info.reward if sim.reward_info else None

        # filter out simulations based on the flags
        if only_show_failed:
            if is_successful(reward):
                continue
        if only_show_all_failed:
            if num_success[sim.task_id] > 0:
                continue
        if is_successful(reward):
            reward_str = "✅"
        elif is_abstained(sim.termination_reason):
            reward_str = "⛔️"
        else:
            reward_str = "❌"
        db_match = "N/A"
        if sim.reward_info and sim.reward_info.db_check:
            db_match = "YES" if sim.reward_info.db_check.db_match else "NO"

        # Create text with task ID
        task_text = Text()
        task_text.append(f"{i}.", style="cyan")
        task_text.append(" Task: ")
        task_text.append(sim.task_id)  # This will display square brackets correctly
        duration_str = f"{sim.duration:.2f}s" if sim.duration is not None else "N/A"
        agent_cost_str = f"${sim.agent_cost:.4f}" if sim.agent_cost is not None else "N/A"
        task_text.append(
            f" | Trial: {sim.trial} | Reward: {reward_str} | Duration: {duration_str} | Turns: {len(sim.messages)} rounds | Cost: {agent_cost_str} | DB Match: {db_match} | "
        )

        ConsoleDisplay.console.print(task_text)

    if only_show_all_failed:
        num_all_failed = len([1 for v in num_success.values() if v == 0])
        ConsoleDisplay.console.print(f"Total number of failed trials: {num_all_failed}")




import re

def _parse_sim_filename(path):
    """
    解析 tau-bench 的 simulation 文件名成结构化字段。

    兼容形式（示例）：
    - ReAct_retail_trial_5_llm_agent_react_qwen2.5-14b_user_simulator_qwen2.5-14b_temperature1.json
    - User_accuracy_airline_trial_5_llm_agent_gt_qwen-2.5-14b_user_simulator_qwen-2.5-14b_temperature1.json
    - User_state_retail_trial_5_llm_agent_gt_qwen-2.5-32b_user_simulator_state_tracker_qwen-2.5-7b_temperature1.json
    - baseline_retail_trial_5_llm_agent_qwen-2.5-32b_user_simulator_qwen-2.5-32b_temperature1.json
    - baseline_telecom_trial_5_llm_agent_qwen-2.5-7b_user_simulator_qwen-2.5-7b_temperature1.json
    """
    fname = path.name

    # 从后往前匹配 tail：trial + agent + user + model + temp
    tail_pattern = re.compile(
        r"^(?P<prefix>.+)_trial_(?P<trial>\d+)_"          # prefix + trial
        r"(?P<agent_cat>llm_agent(?:_[^_]+)*)_"           # llm_agent / llm_agent_gt / llm_agent_react / ...
        r"(?P<agent_model>qwen[^_]+)_"                    # qwen-2.5-32b 或 qwen2.5-14b
        r"(?P<user_cat>user_.+?)_"                        # user_simulator / user_simulator_state_tracker / ...
        r"(?P<user_model>qwen[^_]+)_"                     # qwen-2.5-7b 等
        r"temperature(?P<temp>[\d\.]+)\.json$"            # temperature1 / temperature0.7 等
    )

    m = tail_pattern.match(fname)
    if not m:
        return None

    d = m.groupdict()

    # prefix 一般是： ReAct_retail / User_accuracy_airline / baseline_retail / User_state_retail ...
    prefix = d["prefix"]
    if "_" in prefix:
        category, task = prefix.rsplit("_", 1)
    else:
        category, task = prefix, "unknown"

    d["category"] = category            # ReAct / User_accuracy / baseline / User_state / ...
    d["task"] = task                    # retail / airline / telecom / ...
    return d



# -------------------------------------------------------
# 美观打印
# -------------------------------------------------------
def display_pass1_for_all_files(sim_files):
    """Display Pass^1 for each simulation results file with beautiful formatting."""
    console = ConsoleDisplay.console

    console.print()
    console.print(Panel.fit(
        "[bold blue]Pass^1 for All Simulation Files[/]\n"
        "[dim]Pass^1 is computed independently for each simulation file (k=1).[/]",
        border_style="blue"
    ))

    for sim_path in sim_files:
        fname = sim_path.name
        info = _parse_sim_filename(sim_path)

        if info is None:
            # 解析失败就回退成一行简单输出+N/A，但不中断
            line = Text()
            line.append("• ", style="cyan")
            line.append(fname, style="bold")
            line.append("  ")
            line.append("(unrecognized filename pattern)", style="red")
            console.print(line)

            # 仍然尝试算一下 Pass^1
            try:
                results = Results.load(sim_path)
                metrics = compute_metrics(results)
                pass1 = metrics.pass_hat_ks.get(1)
            except Exception as e:
                console.print(f"   [red]Error computing Pass^1:[/] {e}")
                pass1 = None

            if pass1 is None:
                console.print("   Pass^1: [bold red]N/A[/]")
            else:
                console.print(f"   Pass^1: [bold green]{pass1:.3f}[/] ✓")
            continue

        # ====== 漂亮的头部信息 ======
        task  = f"[bold cyan]{info['task']}[/]"
        trial = f"[green]{info['trial']}[/]"

        # category 示例: ReAct / User_accuracy / baseline / User_state
        category = info["category"]

        agent = f"[red]{info['agent_cat']}[/] ({info['agent_model']})"
        user  = f"[magenta]{info['user_cat']}[/] ({info['user_model']})"
        temp  = f"[yellow]{info['temp']}[/]"

        header = (
            f"[bold]{category}[/] | "
            f"task={task} | "
            f"trial={trial} | "
            f"agent: {agent} | "
            f"user: {user} | "
            f"temp={temp}"
        )


        # ====== 计算 Pass^1 ======
        try:
            results = Results.load(sim_path)
            metrics = compute_metrics(results)
            pass1 = metrics.pass_hat_ks.get(1)
        except Exception as e:
            console.print(f"   [red]Error computing Pass^1:[/] {e}")
            pass1 = None

        if pass1 is None:
            console.print("   Pass^1: [bold red]N/A[/]")
        else:
            val = f"{pass1:.3f}"
            if pass1 >= 0.6:
                color = "green"
            elif pass1 >= 0.3:
                color = "yellow"
            else:
                color = "red"
            console.print(header  + f"   Pass^1: [bold {color}]{val}[/] ✓")


def display_available_files(files):
    """Display a numbered list of available simulation files."""
    ConsoleDisplay.console.print("\n[bold blue]Available Simulation Files:[/]")
    for i, file in enumerate(files, 1):
        ConsoleDisplay.console.print(f"[cyan]{i}.[/] {file.name}")


def display_simulation_with_task(
    simulation, task, results_file: str, sim_index: int, show_details: bool = True
):
    """Display a simulation along with its associated task."""
    ConsoleDisplay.console.print("\n" + "=" * 80)  # Separator
    ConsoleDisplay.console.print("[bold blue]Task Details:[/]")
    ConsoleDisplay.display_task(task)

    ConsoleDisplay.console.print("\n" + "=" * 80)  # Separator
    ConsoleDisplay.console.print("[bold blue]Simulation Details:[/]")
    ConsoleDisplay.display_simulation(simulation, show_details=show_details)
    # Prompt for notes
    ConsoleDisplay.console.print("\n" + "=" * 80)  # Separator
    ConsoleDisplay.console.print("[bold blue]Add Notes:[/]")
    note = Prompt.ask("Enter your notes about this simulation (press Enter to skip)")

    if note.strip():
        save_simulation_note(simulation, task, note, results_file, sim_index)
        ConsoleDisplay.console.print("[green]Note saved successfully![/]")


def parse_key(key: str) -> tuple[str, int]:
    """Parse a key into a task ID and trial number."""
    task_id, trial = key.split("-")
    return task_id, int(trial)


def find_task_by_id(tasks, task_id):
    """Find a task in the task list by its ID."""
    for task in tasks:
        if task.id == task_id:
            return task
    return None


def find_simulation_by_task_id_and_trial(results, task_id, trial):
    """Get a simulation by its task ID and trial number."""
    return next(
        (
            sim
            for sim in results.simulations
            if sim.task_id == task_id and sim.trial == trial
        ),
        None,
    )


def save_simulation_note(
    simulation, task, note: str, results_file: str, sim_index: int
):
    """Save a note about a simulation to a CSV file."""
    notes_file = Path(DATA_DIR) / "simulations" / "simulation_notes.csv"
    file_exists = notes_file.exists()

    # Prepare the row data
    row = {
        "timestamp": datetime.now().isoformat(),
        "simulation_id": simulation.id,
        "task_id": simulation.task_id,
        "trial": simulation.trial,
        "duration": simulation.duration,
        "reward": simulation.reward_info.reward if simulation.reward_info else None,
        "db_match": simulation.reward_info.db_check.db_match
        if simulation.reward_info and simulation.reward_info.db_check
        else None,
        "results_file": results_file,
        "sim_index": sim_index,
        "note": note,
    }

    # Write to CSV file
    with open(notes_file, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=row.keys())
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)


def main(
    sim_file: Optional[str] = None,
    only_show_failed: bool = False,
    only_show_all_failed: bool = False,
    sim_dir: Optional[str] = None,
):
    # Get available simulation files
    if sim_file is None:
        custom_sim_dir = Path(sim_dir) if sim_dir else None
        sim_files = get_available_simulations(custom_sim_dir)
    else:
        sim_files = [Path(sim_file)]

    if not sim_files:
        dir_path = sim_dir if sim_dir else f"{DATA_DIR}/simulations"
        ConsoleDisplay.console.print(f"[red]No simulation files found in {dir_path}[/]")
        return

    results = None
    current_file = None
    while True:
        # Show main menu
        ConsoleDisplay.console.print("\n[bold yellow]Main Menu:[/]")
        ConsoleDisplay.console.print("1. Select simulation file")
        ConsoleDisplay.console.print(
            "   [dim]Choose a simulation results file to load and analyze[/]"
        )
        if results:
            ConsoleDisplay.console.print("2. View agent performance metrics")
            ConsoleDisplay.console.print("   [dim]Display agent performance metrics[/]")
            ConsoleDisplay.console.print("3. View simulation")
            ConsoleDisplay.console.print(
                "   [dim]Examine a specific simulation in detail with all its data[/]"
            )
            ConsoleDisplay.console.print("4. View task details")
            ConsoleDisplay.console.print(
                "   [dim]Look at the configuration and parameters of a specific task[/]"
            )
            ConsoleDisplay.console.print("5. Exit")
            ConsoleDisplay.console.print("   [dim]Close the simulation viewer[/]")
            choices = ["1", "2", "3", "4", "5"]
            default_choice = "3"
        else:

            ConsoleDisplay.console.print("2. View Pass^1 for all simulation files")
            ConsoleDisplay.console.print(
                "   [dim]Compute Pass^1 (k=1) for each results file in this directory[/]"
            )
            ConsoleDisplay.console.print("3. Exit")
            ConsoleDisplay.console.print("   [dim]Close the simulation viewer[/]")
            choices = ["1", "2", "3"]
            default_choice = "1"


        choice = Prompt.ask(
            "\nWhat would you like to do?", choices=choices, default=default_choice
        )

        if choice == "1":
            # Show available files and get selection
            display_available_files(sim_files)
            # default to view the last file
            file_num = IntPrompt.ask(
                f"\nSelect file number (1-{len(sim_files)})", default=len(sim_files)
            )

            if 1 <= file_num <= len(sim_files):
                try:
                    current_file = sim_files[file_num - 1].name
                    results = Results.load(sim_files[file_num - 1])
                    ConsoleDisplay.console.print(
                        f"\n[bold green]Loaded {len(results.simulations)} simulations from {current_file}[/]"
                    )
                    results.simulations = sorted(
                        results.simulations, key=lambda x: (x.task_id, x.trial)
                    )
                except Exception as e:
                    ConsoleDisplay.console.print(
                        f"[red]Error loading results:[/] {str(e)}"
                    )
            else:
                ConsoleDisplay.console.print("[red]Invalid file number[/]")

        elif not results and choice == "2":
            # NEW: 查看所有 simulation file 的 Pass^1
            ConsoleDisplay.console.clear()
            display_pass1_for_all_files(sim_files)
            continue

        elif not results and choice == "3":
            # 没有 results 时选择 3 -> 退出
            break

        elif results and choice == "2":
            # Display metrics
            ConsoleDisplay.console.clear()
            metrics = compute_metrics(results)
            ConsoleDisplay.display_agent_metrics(metrics)
            continue

        elif results and choice == "3":
            # Show list of simulations
            display_simulation_list(results, only_show_failed, only_show_all_failed)

            # Get simulation selection by index
            sim_count = len(results.simulations)
            sim_index = IntPrompt.ask(
                f"\nEnter simulation number (1-{sim_count})", default=1
            )

            if 1 <= sim_index <= sim_count:
                sim = results.simulations[sim_index - 1]
                task = find_task_by_id(results.tasks, sim.task_id)
                if task:
                    display_simulation_with_task(
                        sim, task, current_file, sim_index, show_details=True
                    )
                else:
                    ConsoleDisplay.console.print(
                        f"[red]Warning: Could not find task for simulation {sim.id}[/]"
                    )
                    ConsoleDisplay.display_simulation(sim, show_details=True)
                continue
            else:
                ConsoleDisplay.console.print("[red]Invalid simulation number[/]")
                continue

        elif results and choice == "4":
            # Show list of tasks
            ConsoleDisplay.console.print("\n[bold blue]Available Tasks:[/]")
            for i, task in enumerate(results.tasks, 1):
                task_text = Text()
                task_text.append(f"{i}.", style="cyan")
                task_text.append(" Task ID: ")
                task_text.append(task.id)  # This will display square brackets correctly
                ConsoleDisplay.console.print(task_text)

            # Get task selection
            task_count = len(results.tasks)
            task_num = IntPrompt.ask(f"\nEnter task number (1-{task_count})", default=1)

            if 1 <= task_num <= task_count:
                ConsoleDisplay.console.clear()
                ConsoleDisplay.display_task(results.tasks[task_num - 1])
                continue
            else:
                ConsoleDisplay.console.print("[red]Invalid task number[/]")
                continue

        else:  # Exit options
            break

    ConsoleDisplay.console.print("\n[green]Thanks for using the simulation viewer![/]")


if __name__ == "__main__":
    main()

