app/loader.py 用用户输入拼接路径，存在路径穿越风险。
app/runner.py 以 shell=True 执行外部输入，存在命令注入风险。
app/utils.py 的路径是常量、子进程使用参数列表，未发现同类风险。
