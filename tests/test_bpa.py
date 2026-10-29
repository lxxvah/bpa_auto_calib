# test_bpa_only.py
import time
import queue
import threading
from device.bpa_service import BPAService

def run_debug():
    print("="*50)
    print("⚙️ BPA 700 多档位测试 (完全按官方逻辑)")
    print("="*50)

    bpa_srv = BPAService(queue.Queue())
    bpa_srv.connect()
    
    for _ in range(50):
        if bpa_srv.is_connected:
            break
        time.sleep(0.1)
    
    if not bpa_srv.is_connected:
        print("❌ BPA 连接失败")
        return
    print("✅ BPA 连接成功！")

    targets = [100, 200]
    
    try:
        for target in targets:
            print(f"\n▶ 开始充气到 {target} mmHg")
            
            # 1. 独立发起测试
            if not bpa_srv.start_pressurize(target, max_hold_sec=100):
                print(f"❌ {target} 充气超时失败")
                break
            
            actual = bpa_srv.current_pressure
            print(f"✅ {target} 稳压完成，当前气压 {actual:.2f} mmHg")
            print("   [模拟 DUT 交互 2 秒]...")
            time.sleep(2.0) 
            
            # 2. 🌟 关键：每次测完，立刻强制复位并泄气
            print(f"   [复位并泄气，准备下一个档位]...")
            bpa_srv.stop_pressure()
            
        print("\n🏁 所有档位完成")
    except Exception as e:
        print(f"❌ 异常: {e}")
    finally:
        print("BPA 最终清理...")
        bpa_srv.stop_pressure()
        bpa_srv.close()
        print("调试结束。")

if __name__ == "__main__":
    run_debug()