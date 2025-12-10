import os
import sys
sys.path.append("/public/home/sjtu_zhenghang/workspace/AgentEnv/Tau2-bench")
from data.tau2.train_datas.utils import Task, Action
import json

from data.tau2.train_datas.retail.tasks_dev import TASKS_DEV
from data.tau2.train_datas.retail.tasks_train import TASKS_TRAIN

# print("Possible Action Tools:")


# for i in range(3):
#     print(f"Example{i+1}:")
#     print(f"Actions: {TASKS_DEV[i].actions}\nUser Profile: {TASKS_DEV[i].instruction}")

# print("YOUR TASK: ")
# print(f"Actions: {TASKS_TRAIN[0].actions}\nCurrent User Profile: {TASKS_TRAIN[0].instruction}\nRefined User Profile:")

for i in range(5):
    print(f"Draft User Profile Example{i+1}:")
    print(f"Actions: {TASKS_TRAIN[i+10].actions}\nDraft User Profile: {TASKS_TRAIN[i+10].instruction}\n")