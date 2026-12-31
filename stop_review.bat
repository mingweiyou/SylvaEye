@echo off
cd /d "%~dp0"
if not exist data mkdir data
echo stop>data\review.stop
echo Requested SylvaEye review server shutdown.
