"""Lead-vocal separation for the music-video singer (Mel-Band RoFormer).

``runner.separate_vocals`` runs the network in a short-lived child process, so
the caller (a Celery worker) never holds CUDA or the weights after it returns.
"""
