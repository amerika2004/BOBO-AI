"""Windows hardware inventory and available live sensor readings."""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

_LOCK = threading.Lock()
_CACHE = (0.0, {})
_INVENTORY_AT = 0.0
_SCRIPT = r"""
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$ErrorActionPreference = 'SilentlyContinue'
function Read-HardwareClass($class, $properties) {
    @(Get-CimInstance -ClassName $class | Select-Object -Property $properties)
}
$result = [ordered]@{
    computer = @(Read-HardwareClass 'Win32_ComputerSystem' @('Manufacturer','Model','SystemType','TotalPhysicalMemory'))
    cpu = @(Read-HardwareClass 'Win32_Processor' @('Name','Manufacturer','NumberOfCores','NumberOfLogicalProcessors','MaxClockSpeed','CurrentClockSpeed','L2CacheSize','L3CacheSize','SocketDesignation'))
    memory = @(Read-HardwareClass 'Win32_PhysicalMemory' @('Manufacturer','PartNumber','Capacity','Speed','ConfiguredClockSpeed','MemoryType','SMBIOSMemoryType','DeviceLocator'))
    graphics = @(Read-HardwareClass 'Win32_VideoController' @('Name','DriverVersion','VideoProcessor','AdapterRAM','CurrentHorizontalResolution','CurrentVerticalResolution','CurrentRefreshRate'))
    disks = @(Read-HardwareClass 'Win32_DiskDrive' @('Model','InterfaceType','MediaType','Size','FirmwareRevision','Partitions'))
    volumes = @(Read-HardwareClass 'Win32_LogicalDisk' @('DeviceID','FileSystem','Size','FreeSpace','DriveType'))
    board = @(Read-HardwareClass 'Win32_BaseBoard' @('Manufacturer','Product','Version'))
    bios = @(Read-HardwareClass 'Win32_BIOS' @('Manufacturer','SMBIOSBIOSVersion','ReleaseDate'))
    os = @(Read-HardwareClass 'Win32_OperatingSystem' @('Caption','Version','BuildNumber','OSArchitecture','TotalVisibleMemorySize','FreePhysicalMemory'))
    audio = @(Read-HardwareClass 'Win32_SoundDevice' @('Name','Manufacturer','Status'))
    adapters = @(Get-CimInstance -ClassName Win32_NetworkAdapter | Where-Object PhysicalAdapter -eq $true |
      Select-Object Name,Manufacturer,Speed,AdapterType)
    peripherals = @(Read-HardwareClass 'Win32_PnPEntity' @('Name','Manufacturer','PNPClass','Status') | Where-Object Name)
    battery = @(Read-HardwareClass 'Win32_Battery' @('Name','BatteryStatus','EstimatedChargeRemaining','EstimatedRunTime'))
    cpuPerformance = @(Get-CimInstance -ClassName 'Win32_PerfFormattedData_Counters_ProcessorInformation' |
      Where-Object Name -eq '_Total' | Select-Object Name,ProcessorFrequency,PercentProcessorUtility,PercentofMaximumFrequency)
    thermalZones = @(Get-CimInstance -Namespace 'root/wmi' -ClassName 'MSAcpi_ThermalZoneTemperature' |
      Select-Object InstanceName,CurrentTemperature)
}
try {
    $result.hardwareSensors = @(Get-CimInstance -Namespace 'root/LibreHardwareMonitor' -ClassName Sensor |
      Select-Object Name,SensorType,Value,Min,Max,Identifier)
} catch { $result.hardwareSensors = @() }
$result | ConvertTo-Json -Depth 6 -Compress
"""


_LIVE = r"""
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$ErrorActionPreference = 'SilentlyContinue'
[ordered]@{
    cpuPerformance = @(Get-CimInstance -ClassName 'Win32_PerfFormattedData_Counters_ProcessorInformation' |
      Where-Object Name -eq '_Total' | Select-Object Name,ProcessorFrequency,PercentProcessorUtility,PercentofMaximumFrequency)
    thermalZones = @(Get-CimInstance -Namespace 'root/wmi' -ClassName 'MSAcpi_ThermalZoneTemperature' |
      Select-Object InstanceName,CurrentTemperature)
    hardwareSensors = @(Get-CimInstance -Namespace 'root/LibreHardwareMonitor' -ClassName Sensor |
      Select-Object Name,SensorType,Value,Min,Max,Identifier)
    volumes = @(Get-CimInstance -ClassName Win32_LogicalDisk | Select-Object DeviceID,FileSystem,Size,FreeSpace,DriveType)
    os = @(Get-CimInstance -ClassName Win32_OperatingSystem |
      Select-Object Caption,Version,BuildNumber,OSArchitecture,TotalVisibleMemorySize,FreePhysicalMemory)
} | ConvertTo-Json -Depth 6 -Compress
"""


def _run(args, timeout=15):
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, check=True,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout


def _nvidia():
    executable = shutil.which("nvidia-smi")
    if not executable:
        candidate = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "NVIDIA Corporation/NVSMI/nvidia-smi.exe"
        if candidate.is_file():
            executable = str(candidate)
    if not executable:
        return []
    fields = ("name", "temperature.gpu", "clocks.current.graphics", "clocks.current.memory",
              "utilization.gpu", "memory.total", "memory.used", "power.draw", "power.limit",
              "fan.speed", "driver_version", "pcie.link.gen.current", "pcie.link.width.current",
              "clocks.max.graphics", "clocks.max.memory")
    try:
        raw = _run([executable, "--query-gpu=" + ",".join(fields), "--format=csv,noheader,nounits"], 5)
        return [dict(zip(fields, (v.strip() for v in row), strict=True))
                for row in csv.reader(io.StringIO(raw)) if len(row) == len(fields)]
    except (OSError, subprocess.SubprocessError):
        return []


def device_specs():
    global _CACHE, _INVENTORY_AT
    with _LOCK:
        now = time.monotonic()
        if now - _CACHE[0] < 5:
            return _CACHE[1]
        result = {"host": {}, "nvidia": [], "notes": []}
        if os.name == "nt":
            try:
                inventory_due = not _CACHE[1].get("host") or now - _INVENTORY_AT >= 300
                script = _SCRIPT if inventory_due else _LIVE
                fresh = json.loads(_run(["powershell.exe", "-NoProfile", "-NonInteractive",
                                         "-Command", script], 30))
                result["host"] = fresh if inventory_due else {**_CACHE[1]["host"], **fresh}
                if inventory_due:
                    _INVENTORY_AT = now
            except (OSError, ValueError, subprocess.SubprocessError):
                result["notes"].append("Не удалось получить часть данных Windows.")
            result["nvidia"] = _nvidia()
        if not result["host"].get("hardwareSensors"):
            result["notes"].append("Датчики CPU, вентиляторов и накопителей могут требовать работающего LibreHardwareMonitor с WMI.")
        result["notes"].append("Частоты и температуры показываются только при наличии показаний драйвера. Thermal zones относятся к зонам ACPI.")
        result["sampled_at"] = time.time()
        _CACHE = (time.monotonic(), result)
        return result
