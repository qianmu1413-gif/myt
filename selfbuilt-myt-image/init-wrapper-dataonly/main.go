package main

import (
	"fmt"
	"io"
	"os"
	"os/exec"
	"strings"
	"syscall"
)

const (
	agentPath       = "/usr/local/bin/myt-agent-dataonly"
	defaultInitPath = "/init"
	installArgument = "--install-init-wrapper"
)

func main() {
	if len(os.Args) == 2 && os.Args[1] == installArgument {
		executable, err := os.Executable()
		if err == nil {
			err = installInitWrapper(executable, defaultInitPath)
		}
		if err != nil {
			fmt.Fprintf(os.Stderr, "failed to install init wrapper: %v\n", err)
			os.Exit(125)
		}
		return
	}

	runtimeArguments := os.Args[1:]
	if !isAndroidInternalStage(runtimeArguments) {
		startAgent(runtimeArguments)
	}

	initPath := androidInitPath(os.Environ())
	argv := androidInitArguments(os.Environ(), runtimeArguments)
	if err := syscall.Exec(initPath, argv, os.Environ()); err != nil {
		fmt.Fprintf(os.Stderr, "failed to exec Android init: %v\n", err)
		os.Exit(127)
	}
}

func installInitWrapper(source string, destination string) error {
	sourceFile, err := os.Open(source)
	if err != nil {
		return fmt.Errorf("open wrapper source: %w", err)
	}
	defer sourceFile.Close()

	if err := os.Remove(destination); err != nil && !os.IsNotExist(err) {
		return fmt.Errorf("remove init link: %w", err)
	}
	temporary := destination + ".myt-install"
	_ = os.Remove(temporary)
	destinationFile, err := os.OpenFile(temporary, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o755)
	if err != nil {
		return fmt.Errorf("create temporary init wrapper: %w", err)
	}
	_, copyErr := io.Copy(destinationFile, sourceFile)
	closeErr := destinationFile.Close()
	if copyErr != nil {
		_ = os.Remove(temporary)
		return fmt.Errorf("copy init wrapper: %w", copyErr)
	}
	if closeErr != nil {
		_ = os.Remove(temporary)
		return fmt.Errorf("close init wrapper: %w", closeErr)
	}
	if err := os.Rename(temporary, destination); err != nil {
		_ = os.Remove(temporary)
		return fmt.Errorf("activate init wrapper: %w", err)
	}
	return nil
}

func startAgent(runtimeArguments []string) {
	if info, err := os.Stat(agentPath); err == nil && !info.IsDir() {
		cmd := exec.Command(agentPath)
		cmd.Stdout = os.Stdout
		cmd.Stderr = os.Stderr
		cmd.Env = agentEnvironment(os.Environ(), runtimeArguments)
		if err := cmd.Start(); err != nil {
			fmt.Fprintf(os.Stderr, "failed to start data-only agent: %v\n", err)
		}
	}
}

func androidInitPath(environment []string) string {
	for _, item := range environment {
		value, found := strings.CutPrefix(item, "MYT_ANDROID_INIT=")
		if found && strings.HasPrefix(value, "/") {
			return value
		}
	}
	return defaultInitPath
}

func androidInitArguments(environment []string, runtimeArguments []string) []string {
	result := []string{defaultInitPath}
	if isAndroidInternalStage(runtimeArguments) {
		return append(result, runtimeArguments...)
	}
	for _, item := range environment {
		value, found := strings.CutPrefix(item, "MYT_ANDROID_INIT_FIXED_ARGS=")
		if found {
			result = append(result, strings.Fields(value)...)
			break
		}
	}
	return append(result, runtimeArguments...)
}

func isAndroidInternalStage(runtimeArguments []string) bool {
	if len(runtimeArguments) == 0 {
		return false
	}
	return runtimeArguments[0] == "selinux_setup" || runtimeArguments[0] == "second_stage"
}

func agentEnvironment(environment []string, arguments []string) []string {
	for _, item := range environment {
		if strings.HasPrefix(item, "MYT_AGENT_TOKEN=") && len(strings.TrimPrefix(item, "MYT_AGENT_TOKEN=")) >= 32 {
			return environment
		}
	}

	for _, argument := range arguments {
		token, found := strings.CutPrefix(argument, "androidboot.ro.kernel.syfToken=")
		if !found || len(token) < 32 {
			continue
		}
		result := make([]string, 0, len(environment)+1)
		for _, item := range environment {
			if !strings.HasPrefix(item, "MYT_AGENT_TOKEN=") {
				result = append(result, item)
			}
		}
		return append(result, "MYT_AGENT_TOKEN="+token)
	}
	return environment
}
