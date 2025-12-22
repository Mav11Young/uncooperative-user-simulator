from dataclasses import dataclass, field
from typing import Optional

@dataclass
class DifficultyConfig:
    """
    难度配置类
    可以通过指定 level ('easy', 'medium', 'hard') 来自动初始化所有参数。
    也可以显式传入具体参数来覆盖 level 的默认值。
    """
    # 核心参数：难度等级
    level: str = "medium"

    # 具体配置项 (默认值为 None，表示使用 level 对应的预设值)
    num_tasks: Optional[int] = None
    condition_prob: Optional[float] = None
    complex_constraints: Optional[bool] = None
    
    # 鉴权相关概率
    prob_auth_forgot: Optional[float] = None     # 忘记邮箱
    prob_auth_withhold: Optional[float] = None   # 拒绝提供邮箱 (隐私陷阱)
    
    # 记忆相关概率
    prob_forget_order_id: Optional[float] = None # 忘记订单号

    def __post_init__(self):
        """在此处根据 level 初始化未指定的参数"""
        
        # 1. 定义预设配置 (Profiles)
        PRESETS = {
            "easy": {
                "num_tasks": 1,
                "condition_prob": 0.0,          # 全是直接指令，无复杂流程
                "complex_constraints": False,   # 简单的换货/退货
                "prob_auth_forgot": 0.0,        # 完美记忆
                "prob_auth_withhold": 0.0,      # 配合度高
                "prob_forget_order_id": 0.0     # 记得所有订单号
            },
            "medium": {
                "num_tasks": 2,                 # 1-2个任务
                "condition_prob": 0.4,          # 40% 概率出现条件判断
                "complex_constraints": False,   # 主要是属性匹配
                "prob_auth_forgot": 0.1,        # 偶尔忘邮箱
                "prob_auth_withhold": 0.1,      # 偶尔隐私陷阱
                "prob_forget_order_id": 0.2     # 20% 概率忘订单号
            },
            "hard": {
                "num_tasks": 3,                 # 多任务并发
                "condition_prob": 0.8,          # 绝大多数是复杂流程(If-Then/Fallback)
                "complex_constraints": True,    # 涉及价格比较、组合属性、原子操作
                "prob_auth_forgot": 0.6,        # 经常忘
                "prob_auth_withhold": 0.3,      # 经常拒绝提供 (高鉴权难度)
                "prob_forget_order_id": 0.9     # 一半概率不记得订单号
            }
        }

        # 校验 level 输入
        if self.level not in PRESETS:
            raise ValueError(f"Unknown difficulty level: {self.level}. Options: {list(PRESETS.keys())}")

        # 2. 获取当前档位的默认值
        defaults = PRESETS[self.level]

        # 3. 填充逻辑：只有当用户没传值(None)时，才使用默认值
        if self.num_tasks is None:
            self.num_tasks = defaults["num_tasks"]
            
        if self.condition_prob is None:
            self.condition_prob = defaults["condition_prob"]
            
        if self.complex_constraints is None:
            self.complex_constraints = defaults["complex_constraints"]
            
        if self.prob_auth_forgot is None:
            self.prob_auth_forgot = defaults["prob_auth_forgot"]
            
        if self.prob_auth_withhold is None:
            self.prob_auth_withhold = defaults["prob_auth_withhold"]
            
        if self.prob_forget_order_id is None:
            self.prob_forget_order_id = defaults["prob_forget_order_id"]