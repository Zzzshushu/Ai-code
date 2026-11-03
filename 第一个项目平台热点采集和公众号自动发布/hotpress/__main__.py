"""python -m hotpress 入口：立即执行一轮采集。"""
from hotpress.pipeline import run_once

if __name__ == "__main__":
    run_once()
    print("采集完成")
