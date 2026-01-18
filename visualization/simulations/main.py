import streamlit as st
import json
import os
from stack_utils import calculate_stack_states

# 设置页面配置，使用宽屏模式
st.set_page_config(page_title="Tau-Bench Visualizer", layout="wide")

# -----------------------------------------------------------------------------
# 0. 全局样式注入 (CSS)
# -----------------------------------------------------------------------------
st.markdown("""
<style>
    /* 1. 全局字体增大 */
    html, body, [class*="css"] {
        font-size: 22px; 
    }
    
    /* 2. 针对 JSON 代码块的字体调整 */
    code {
        font-size: 20px !important;
        font-family: 'Consolas', 'Courier New', monospace !important;
    }
    
    /* 3. 调整 Expander 标题 */
    .streamlit-expanderHeader {
        font-size: 20px !important;
        font-weight: bold;
    }

    /* 4. 选中状态的高亮样式 */
    .selected-msg {
        border: 3px solid #ff4b4b !important;
    }
    
    /* 5. 调整左侧选择按钮的样式 */
    div.stButton > button:first-child {
        height: 3em;
        width: 100%;
        padding: 0px;
    }

    /* 6. 强制代码块 (st.code) 自动换行 */
    /* 同时命中 stCodeBlock 容器、pre 标签和 code 标签 */
    div[data-testid="stCodeBlock"],
    div[data-testid="stCodeBlock"] pre,
    div[data-testid="stCodeBlock"] code {
        white-space: pre-wrap !important;  /* 强制换行 */
        word-break: break-word !important; /* 强制打断长单词 */
        overflow-wrap: break-word !important;
    }
</style>
""", unsafe_allow_html=True)

# -----------------------------------------------------------------------------
# 1. 数据加载与处理
# -----------------------------------------------------------------------------

@st.cache_data
def load_data(file_path: str):
    """
    从给定路径加载 JSON 数据。
    说明：这里假设在调用前已经检查过路径存在性。
    """
    with open(file_path, "r", encoding="utf-8") as f:
        return json.load(f)

def get_task_map(data):
    return {t['id']: t for t in data['tasks']}

def get_simulations_by_task(data):
    sims = {}
    for sim in data['simulations']:
        tid = sim['task_id']
        if tid not in sims:
            sims[tid] = []
        sims[tid].append(sim)
    return sims


@st.cache_data
def load_eval_data(file_path: str):
    """加载用户模拟器评估结果 JSON。"""
    with open(file_path, "r", encoding="utf-8") as f:
        return json.load(f)


# 评估结果目录（目前写死为 retail v2 / GPT4.1 / Base-retail）
EVAL_BASE_DIR = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/user_simulator/evaluation/results/v3/GPT4.1/raw"

# -----------------------------------------------------------------------------
# 2. 侧边栏与主逻辑
# -----------------------------------------------------------------------------

st.sidebar.title("🎛️ 控制面板")
file_path = st.sidebar.text_input("输入 Simulation JSON 文件路径", value="", help="请输入本地的 Simulation JSON 完整路径")

# Stack Version Selector
stack_version = st.sidebar.selectbox(
    "选择 Stack Version",
    ["v2", "v3", "tool_v0", "tool_v1"],
    index=3,  # Default to v3
    help="选择用户模拟器使用的 Stack 版本"
)

# 评估结果文件选择（基于 simulation 文件名）
eval_data = None
selected_eval_file = None
eval_file_path = None

# 如果已输入 simulation 文件路径，尝试查找对应的评估文件
if file_path and os.path.isfile(file_path):
    SIMULATION_BASE_DIR = "/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench/data/simulations/"
    assert file_path.startswith(SIMULATION_BASE_DIR)
    sim_filename = file_path.split(SIMULATION_BASE_DIR)[-1]
    
    if os.path.isdir(EVAL_BASE_DIR):
        # 在评估目录中查找与 simulation 文件名匹配的文件
        eval_file_path = os.path.join(EVAL_BASE_DIR, sim_filename)
        print(f"eval_file_path: {eval_file_path}")
        
        if os.path.isfile(eval_file_path):
            # 找到匹配的文件，直接加载
            try:
                eval_data = load_eval_data(eval_file_path)
                st.sidebar.success(f"✅ 已加载评估文件: {sim_filename}")
            except Exception as e:
                st.sidebar.error(f"加载评估结果失败：{e}")
        else:
            # 未找到完全匹配的文件，列出所有可用的评估文件供选择
            all_eval_files = [f for f in os.listdir(EVAL_BASE_DIR)]
            if all_eval_files:
                st.sidebar.warning(f"未找到与 '{sim_filename}' 匹配的评估文件")
                selected_eval_file = st.sidebar.selectbox(
                    "手动选择 User Simulator 评估结果文件",
                    sorted(all_eval_files),
                    help="来自 evaluation/raw 目录的打分结果文件"
                )
                eval_file_path = os.path.join(EVAL_BASE_DIR, selected_eval_file)
                try:
                    eval_data = load_eval_data(eval_file_path)
                except Exception as e:
                    st.sidebar.error(f"加载评估结果失败：{e}")
            else:
                st.sidebar.info("评估目录中未找到任何评估结果文件。")
    else:
        st.sidebar.warning(f"评估结果目录不存在：{EVAL_BASE_DIR}")

# 初始化 Session State
if 'selected_msg_idx' not in st.session_state:
    st.session_state.selected_msg_idx = None

data = None
if file_path:
    if not os.path.isfile(file_path):
        st.sidebar.error(f"文件不存在：{file_path}")
    else:
        try:
            data = load_data(file_path)
        except Exception as e:
            st.sidebar.error(f"读取或解析 JSON 失败：{e}")

if data is not None:
    task_map = get_task_map(data)
    sims_by_task = get_simulations_by_task(data)

    # 选择 Task
    task_ids = sorted(sims_by_task.keys(), key=lambda x: int(x) if x.isdigit() else x)
    selected_task_id = st.sidebar.selectbox("选择 Task ID", task_ids)
    
    current_sims = sims_by_task[selected_task_id]
    
    # 选择 Trial
    sim_options = {f"Trial {i} (Reward: {sim['reward_info']['reward']})": sim for i, sim in enumerate(current_sims)}
    selected_sim_label = st.sidebar.selectbox("选择 Trial", list(sim_options.keys()))
    selected_sim = sim_options[selected_sim_label]
    # 从 label 中解析当前 trial 索引，方便关联评估结果
    try:
        selected_trial_index = int(selected_sim_label.split()[1])
    except Exception:
        selected_trial_index = 0
    
    selected_task = task_map[selected_task_id]
    stack_states_map = calculate_stack_states(stack_version, selected_sim, selected_task)

    # -----------------------------------------------------------------------------
    # 3. 顶部公共区域 (固定不动，随页面滚动)
    # -----------------------------------------------------------------------------
    
    st.title(f"Task {selected_task_id}")
    
    with st.expander("查看完整 User Scenario & Instructions (点击展开)", expanded=False):
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("### 📜 Instructions")
            st.code(json.dumps(selected_task['user_scenario']['instructions'], indent=4, ensure_ascii=False), language='json')
        with c2:
            st.markdown("### 🎯 User Goal State")
            if stack_version == "v2":
                st.code(json.dumps(selected_task['user_scenario']['user_goal_state'], indent=4, ensure_ascii=False), language='json')
            elif stack_version in ["v3", "tool_v0", "tool_v1"]:
                st.code(json.dumps(selected_task['user_scenario']['user_goal_state_v1'], indent=4, ensure_ascii=False), language='json')
            else:
                st.warning(f"Unsupported stack version: {stack_version}")

    st.divider()

    # -----------------------------------------------------------------------------
    # 4. 双栏布局 (核心修改区)
    # -----------------------------------------------------------------------------
    
    col_chat, col_details = st.columns([1.3, 1], gap="medium")
    messages = selected_sim['messages']
    
    # 定义滚动区域的高度 (像素)
    SCROLL_HEIGHT_LEFT = 1000
    SCROLL_HEIGHT_RIGHT = 1000

    # --- 左侧：对话流 (独立滚动) ---
    with col_chat:
        st.subheader("💬 对话流程")
        st.caption("👈 点击左侧小圆点按钮，查看右侧详情")
        
        # 【关键修改】使用 st.container(height=...) 包裹循环内容
        with st.container(height=SCROLL_HEIGHT_LEFT, border=True):
            for idx, msg in enumerate(messages):
                role = msg['role']
                content = msg['content']
                
                # 定义样式
                if role == 'user':
                    avatar = "👤"
                    role_name = "User"
                    bg_color = "#f0f2f6"
                    border_color = "#ddd"
                elif role == 'assistant':
                    avatar = "🤖"
                    role_name = "Agent"
                    bg_color = "#e8fdf5"
                    border_color = "#c3e6cb"
                elif role == 'tool':
                    avatar = "🛠️"
                    role_name = "Tool Output"
                    bg_color = "#fff4e5"
                    border_color = "#ffeeba"
                else:
                    avatar = "❓"
                    role_name = role
                    bg_color = "#ffffff"
                    border_color = "#eee"

                # 标记选中状态
                is_selected = (st.session_state.selected_msg_idx == idx)
                selection_style = "border: 3px solid #ff4b4b;" if is_selected else f"border: 1px solid {border_color};"

                # 布局
                with st.container():
                    c_msg, c_btn = st.columns([0.9, 0.1])

                    with c_msg:
                        # 渲染 HTML 气泡
                        st.markdown(
                            f"""
                            <div style="background-color: {bg_color}; {selection_style} padding: 15px; border-radius: 12px; margin-bottom: 5px;">
                                <div style="font-weight: bold; margin-bottom: 8px; color: #555;">
                                    {avatar} {role_name} <span style="font-size: 0.8em; color: #999; float: right;">#{idx}</span>
                                </div>
                                <div style="font-size: 22px; word-wrap: break-word; white-space: pre-wrap; line-height: 1.6;">{content if content else '<i style="color:#999">(无文本内容)</i>'}</div>
                            </div>
                            """, 
                            unsafe_allow_html=True
                        )

                        # 渲染 Tool Calls
                        if msg.get('tool_calls'):
                            for tc in msg['tool_calls']:
                                st.info(f"🔧 **Call Tool:** `{tc['name']}`")
                                with st.expander("Arguments", expanded=True):
                                    args = tc['arguments']
                                    if isinstance(args, str):
                                        try:
                                            st.json(json.loads(args))
                                        except:
                                            st.code(args, language="text")
                                    else:
                                        st.json(args)
                                        
                    with c_btn:
                        if st.button("🔍", key=f"btn_{idx}", help=f"View Message {idx}"):
                            st.session_state.selected_msg_idx = idx
                            st.rerun()
                            
                st.write("") # Spacer

    # --- 右侧：详情与 Metric (独立滚动) ---
    with col_details:
        # 标签页放在容器外面，这样标签头始终可见；或者放在里面随内容滚动。
        # 这里为了保持Tab头固定，我们把容器放在 Tab 内容里面，或者把 Tab 放在容器里面。
        # 更好的体验是：Tab 头固定，Tab 内部的内容滚动。
        
        tab_details, tab_metrics, tab_user_eval = st.tabs(
            ["📝 消息详情", "📊 评估 Metrics", "📈 User Simulator 打分"]
        )
        
        # === Tab 1: 消息详情 ===
        with tab_details:
            # 【关键修改】使用 st.container(height=...)
            with st.container(height=SCROLL_HEIGHT_RIGHT, border=True):
                if st.session_state.selected_msg_idx is not None:
                    curr_idx = st.session_state.selected_msg_idx
                    if curr_idx < len(messages):
                        msg = messages[curr_idx]
                        
                        st.markdown(f"### 📍 选中消息 (Index {curr_idx})")
                        st.info(f"**Role:** {msg['role']} | **Time:** {msg['timestamp']}")
                        
                        # 只有当它是 User 消息且我们计算出了 stack 信息时才显示
                        if msg['role'] == 'user' and curr_idx in stack_states_map:
                            s_before = stack_states_map[curr_idx]['before']
                            s_after = stack_states_map[curr_idx]['after']
                            if s_before:
                                st.markdown("#### 📚 Agenda Stack Before Operation")
                                st.code(s_before, language='json')
                        else:
                            s_before = s_after = None
                        
                        # 思维链
                        raw = msg.get('raw_data', {})
                        if raw:
                            stack_ops = msg.get('stack_operations')
                            resp_gen = msg.get('response_generation')
                            reasoning = raw.get('message', {}).get('reasoning_content')
                            
                            if stack_ops or resp_gen or reasoning:
                                st.markdown("#### 🧠 Agent Reasoning Process")
                                if reasoning:
                                    st.markdown(f"**Reasoning Content:**\n> {reasoning}")
                                if stack_ops:
                                    st.markdown("**Stack Operations (Planning):**")
                                    st.code(json.dumps(stack_ops, indent=4, ensure_ascii=False), language='json')
                                if s_after:
                                    st.markdown("**Stack After Operation:**")
                                    st.code(s_after, language='json')
                                if resp_gen:
                                    st.markdown("**Response Generation:**")
                                    st.code(json.dumps(resp_gen, indent=4, ensure_ascii=False), language='json')

                        # 完整 JSON
                        st.markdown("#### 📄 完整原始数据")
                        st.code(json.dumps(msg, indent=4, ensure_ascii=False), language='json')
                    else:
                        st.warning("索引失效，请重新选择。")
                else:
                    st.info("👈 请点击左侧每条消息旁边的 '👁️' 按钮，在此处查看详情。")

        # === Tab 2: 评估指标 ===
        with tab_metrics:
            # 【关键修改】使用 st.container(height=...)
            with st.container(height=SCROLL_HEIGHT_RIGHT, border=True):
                st.markdown("### 🏆 Trial Evaluation")
                reward_info = selected_sim['reward_info']
                
                st.markdown(f"# Total Reward: {reward_info['reward']}")
                
                col_m1, col_m2 = st.columns(2)
                col_m1.metric("Agent Cost", f"${selected_sim.get('agent_cost', 0):.4f}")
                col_m2.metric("Duration", f"{selected_sim.get('duration', 0):.2f}s")
                
                st.divider()
                
                # DB Check
                st.markdown("#### 🗄️ Database Check")
                db_check = reward_info.get('db_check', {})
                if not db_check:
                    st.error(f"❌ Simulation failed!")
                else:
                    if db_check.get('db_match'):
                        st.success(f"✅ DB Match (Reward: {db_check.get('db_reward')})")
                    else:
                        st.error(f"❌ DB Mismatch (Reward: {db_check.get('db_reward')})")
                        with st.expander("DB Check Details"):
                            st.code(json.dumps(db_check, indent=4), language='json')
                
                # Action Checks
                st.markdown("#### 🛠️ Action Checks")
                action_checks = reward_info.get('action_checks')
                if action_checks:
                    for i, check in enumerate(action_checks):
                        match = check.get('action_match', False)
                        icon = "✅" if match else "❌"
                        action_name = check.get('action', {}).get('name', 'unknown')
                        
                        st.markdown(f"**{icon} Action {i+1}:** `{action_name}`")
                        
                        with st.expander(f"Details for Action {i+1}", expanded=(not match)):
                             st.code(json.dumps(check, indent=4), language='json')
                else:
                    st.info("No action checks recorded.")

        # === Tab 3: User Simulator 打分 ===
        with tab_user_eval:
            with st.container(height=SCROLL_HEIGHT_RIGHT, border=True):
                st.markdown("### 📈 User Simulator Evaluation")

                if eval_data is None:
                    st.info("未加载到评估结果文件，请在左侧选择一个有效的评估 JSON。")
                else:
                    # eval_data 是一个列表，每个元素对应一个 (task_id, trial) 的打分结果
                    try:
                        records = [
                            item
                            for item in eval_data
                            if str(item.get("task_id")) == str(selected_task_id)
                            and int(item.get("trial", -1)) == int(selected_trial_index)
                        ]
                    except Exception:
                        records = []

                    if not records:
                        st.warning("当前 Task / Trial 未找到匹配的 User Simulator 评估结果。")
                    else:
                        rec = records[0]
                        st.markdown(
                            f"**Task ID:** `{rec.get('task_id')}` | "
                            f"**Trial:** `{rec.get('trial')}` | "
                            f"**Eval Index:** `{rec.get('eval_index')}`"
                        )

                        # Checklist 展示
                        checklist = rec.get("checklist", [])
                        if checklist:
                            st.markdown("#### ✅ Checklist")
                            for i, item in enumerate(checklist):
                                req = item.get("requirement", "")
                                satisfied = item.get("satisfied", "")
                                evidence = item.get("evidence", "")
                                satisfied_flag = str(satisfied).lower() == "true"
                                icon = "✅" if satisfied_flag else "❌"
                                with st.expander(f"{icon} 条目 {i+1}: {req[:80]}...", expanded=not satisfied_flag):
                                    st.markdown(f"**Requirement:** {req}")
                                    st.markdown(f"**Satisfied:** `{satisfied}`")
                                    st.markdown("**Evidence:**")
                                    st.write(evidence)

                        # 评分字典展示
                        pred_dict = rec.get("pred_dict", {})
                        if pred_dict:
                            final_conclusion = pred_dict.get("final_conclusion")
                            if final_conclusion:
                                st.markdown("#### 🧾 Final Conclusion")
                                st.write(final_conclusion)

                            st.markdown("#### 📊 Dimension Scores")
                            for dim_name, dim_val in pred_dict.items():
                                if dim_name == "final_conclusion":
                                    continue
                                st.markdown(f"**{dim_name}**")
                                if isinstance(dim_val, dict):
                                    for sub_name, sub_val in dim_val.items():
                                        if isinstance(sub_val, dict):
                                            score = sub_val.get("score", "")
                                            reasoning = sub_val.get("reasoning", "")
                                            icon = "✅" if score else "❌"
                                            with st.expander(f"{sub_name} (score={score} {icon})", expanded=(not int(score))):
                                                if score != "":
                                                    st.markdown(f"**Score:** `{score}`")
                                                if reasoning:
                                                    st.markdown("**Reasoning:**")
                                                    st.write(reasoning)
                                st.divider()

                        # 原始文本
                        raw_text = rec.get("raw_text")
                        if raw_text:
                            with st.expander("🧪 Raw Eval LLM Output", expanded=False):
                                st.code(raw_text, language="text")
                    
else:
    st.info("👈 请在左侧输入有效的 Simulation JSON 文件路径。")


if __name__ == "__main__":
    pass