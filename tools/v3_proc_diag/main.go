package main

import (
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

func main() {
	for _, path := range []string{"/proc/1/status", "/proc/1/wchan", "/proc/1/syscall", "/proc/1/stack"} {
		printFile(path, nil)
	}
	printFile("/proc/1/mountinfo", func(line string) bool {
		return strings.Contains(line, " /data ") || strings.Contains(line, " /system ") ||
			strings.Contains(line, " /vendor ") || strings.Contains(line, " /product ") ||
			strings.Contains(line, "userdata") || strings.Contains(line, "loop")
	})

	entries, err := os.ReadDir("/proc")
	if err != nil {
		fmt.Printf("/proc: %v\n", err)
		return
	}
	processes := make([]string, 0)
	for _, entry := range entries {
		if !entry.IsDir() || !numeric(entry.Name()) {
			continue
		}
		comm, err := os.ReadFile(filepath.Join("/proc", entry.Name(), "comm"))
		if err == nil {
			processes = append(processes, entry.Name()+" "+strings.TrimSpace(string(comm)))
		}
	}
	sort.Strings(processes)
	fmt.Println("== processes ==")
	for _, process := range processes {
		fmt.Println(process)
	}
}

func printFile(path string, keep func(string) bool) {
	fmt.Printf("== %s ==\n", path)
	data, err := os.ReadFile(path)
	if err != nil {
		fmt.Println(err)
		return
	}
	for _, line := range strings.Split(strings.TrimSpace(string(data)), "\n") {
		if keep == nil || keep(line) {
			fmt.Println(line)
		}
	}
}

func numeric(value string) bool {
	if value == "" {
		return false
	}
	for _, character := range value {
		if character < '0' || character > '9' {
			return false
		}
	}
	return true
}
