"""Reset only the synthetic load decisions and the dedicated hw6 Redis container."""
import asyncio
import subprocess
from database import open_pool


async def clear():
    pool=await open_pool()
    try:
        await pool.execute('DELETE FROM prediction_results WHERE item_id IN (SELECT item_id FROM load_items)')
    finally: await pool.close()


if __name__=='__main__':
    asyncio.run(clear())
    subprocess.run(['docker','compose','exec','-T','redis','redis-cli','FLUSHALL'],check=True)
