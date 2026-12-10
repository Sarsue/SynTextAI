// Syntext launcher: double-click to install, start or update Syntext.
//
// It does what start.sh does, for people who will not open a terminal:
// check Docker, fetch the current docker-compose.selfhost.yml into a Syntext
// folder in the home directory, pull the published image, start it, wait
// until it answers, and open the setup link (or the app, once set up) in the
// browser. Running it again updates Syntext to the newest release.
//
//	Syntext          install, start or update, then open the browser
//	Syntext stop     stop Syntext (your documents and data stay)
//
// SYNTEXT_HOME overrides the folder (default ~/Syntext). Built by
// .github/workflows/launcher.yml for Mac, Windows and Linux.
package main

import (
	"bufio"
	"bytes"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"strconv"
	"strings"
	"time"
)

const (
	composeURL  = "https://raw.githubusercontent.com/Sarsue/SynTextAI/master/docker-compose.selfhost.yml"
	composeFile = "docker-compose.selfhost.yml"
	dockerURL   = "https://docs.docker.com/get-started/get-docker/"
	defaultPort = 3000
	minMemGiB   = 6 // the document reader peaks near 3 GB; the rest is the app, database and system
)

var dir string

func main() {
	code := run(os.Args[1:])
	pause()
	os.Exit(code)
}

func run(args []string) int {
	fmt.Println("Syntext")
	fmt.Println()

	home, err := os.UserHomeDir()
	if err != nil {
		return fail("Could not find your home folder: %v", err)
	}
	dir = os.Getenv("SYNTEXT_HOME")
	if dir == "" {
		dir = filepath.Join(home, "Syntext")
	}

	if len(args) > 0 && args[0] == "stop" {
		if err := ensureDocker(); err != nil {
			return fail("%v", err)
		}
		if err := compose(true, "stop"); err != nil {
			return fail("Could not stop Syntext: %v", err)
		}
		fmt.Println("Syntext is stopped. Your documents and data are kept. Run Syntext again to start it.")
		return 0
	}
	if len(args) > 0 {
		return fail("Unknown command %q. Run Syntext with no command to start it, or with stop to stop it.", args[0])
	}

	if err := ensureDocker(); err != nil {
		return fail("%v", err)
	}
	warnLowMemory()

	if err := os.MkdirAll(dir, 0o755); err != nil {
		return fail("Could not create %s: %v", dir, err)
	}
	if err := fetchCompose(); err != nil {
		return fail("%v", err)
	}
	port, err := ensureEnv()
	if err != nil {
		return fail("%v", err)
	}

	fmt.Println("Downloading the newest Syntext. The first time is a few GB and takes a while.")
	if err := compose(true, "pull", "migrate", "app", "worker", "postgres", "redis"); err != nil {
		if !imagesPresent() {
			return fail("Could not download Syntext. Check your internet connection and run Syntext again.")
		}
		fmt.Println("Could not download a newer Syntext; starting the one already here.")
	}
	fmt.Println("Starting Syntext.")
	if err := compose(true, "up", "-d", "--no-build"); err != nil {
		return fail("Syntext did not start. Run Syntext again; if it fails again, send us the output above.")
	}

	fmt.Print("Waiting for Syntext to answer")
	if !waitHealthy(port, 10*time.Minute) {
		fmt.Println()
		return fail("Syntext did not answer after 10 minutes. See what happened with:\n  cd %q && docker compose -f %s logs app", dir, composeFile)
	}
	fmt.Println()

	link := fmt.Sprintf("http://localhost:%d", port)
	setup := false
	if out, err := composeOutput("exec", "-T", "app", "python", "-m", "api.core.install"); err == nil {
		if l := lastLine(out); strings.HasPrefix(l, "http") {
			link, setup = fixPort(l, port), true
		}
	}

	fmt.Println()
	if setup {
		fmt.Println("Syntext is running. Opening the page to finish setup:")
		fmt.Println()
		fmt.Println("  " + link)
		fmt.Println()
		fmt.Println("Only someone with this link can set Syntext up, so keep it to yourself.")
	} else {
		fmt.Println("Syntext is running at " + link)
	}
	fmt.Println()
	fmt.Println("Syntext keeps running in Docker, and starts again with Docker.")
	fmt.Println("Run Syntext again any time to update it, or with stop to stop it.")
	openBrowser(link)
	return 0
}

// ensureDocker makes sure the docker command, its Compose plugin and a running
// Docker engine are all there, starting Docker Desktop if it is installed but
// not running.
func ensureDocker() error {
	if _, err := exec.LookPath("docker"); err != nil {
		openBrowser(dockerURL)
		return fmt.Errorf("Syntext runs in Docker, which is not installed yet.\nInstall Docker Desktop (the page is opening now), start it once, then run Syntext again.\n  %s", dockerURL)
	}
	if exec.Command("docker", "compose", "version").Run() != nil {
		return fmt.Errorf("Your Docker has no Compose plugin. Update Docker Desktop, or install the plugin:\n  https://docs.docker.com/compose/install/")
	}
	if dockerRunning() {
		return nil
	}
	fmt.Println("Starting Docker.")
	startDockerDesktop()
	for i := 0; i < 60; i++ {
		if dockerRunning() {
			return nil
		}
		time.Sleep(3 * time.Second)
	}
	return fmt.Errorf("Docker is installed but not running. Start Docker Desktop, wait until it says it is running, then run Syntext again.")
}

func dockerRunning() bool {
	return exec.Command("docker", "info").Run() == nil
}

func startDockerDesktop() {
	switch runtime.GOOS {
	case "darwin":
		_ = exec.Command("open", "-a", "Docker").Run()
	case "windows":
		for _, p := range []string{
			filepath.Join(os.Getenv("ProgramFiles"), "Docker", "Docker", "Docker Desktop.exe"),
			filepath.Join(os.Getenv("LOCALAPPDATA"), "Docker", "Docker Desktop.exe"),
		} {
			if _, err := os.Stat(p); err == nil {
				_ = exec.Command(p).Start()
				return
			}
		}
	default:
		_ = exec.Command("systemctl", "--user", "start", "docker-desktop").Run()
	}
}

func warnLowMemory() {
	out, err := exec.Command("docker", "info", "--format", "{{.MemTotal}}").Output()
	if err != nil {
		return
	}
	b, err := strconv.ParseInt(strings.TrimSpace(string(out)), 10, 64)
	if err != nil || b <= 0 {
		return
	}
	gib := float64(b) / (1 << 30)
	if gib < minMemGiB {
		fmt.Printf("Docker has %.1f GB of memory. Syntext needs about 8 GB to read large documents.\n", gib)
		fmt.Println("Raise it in Docker Desktop: Settings, Resources, Memory. Continuing anyway.")
		fmt.Println()
	}
}

// fetchCompose downloads the compose file from the release branch, so it always
// matches the newest image. Offline, an existing copy is used.
func fetchCompose() error {
	path := filepath.Join(dir, composeFile)
	client := &http.Client{Timeout: 30 * time.Second}
	resp, err := client.Get(composeURL)
	if err == nil {
		defer resp.Body.Close()
		if resp.StatusCode == http.StatusOK {
			body, err := io.ReadAll(resp.Body)
			if err == nil && bytes.Contains(body, []byte("services:")) {
				return os.WriteFile(path, body, 0o644)
			}
		}
	}
	if _, statErr := os.Stat(path); statErr == nil {
		fmt.Println("Could not check for a newer Syntext; using the one already here.")
		return nil
	}
	return fmt.Errorf("Could not download Syntext. Check your internet connection and run Syntext again.")
}

// ensureEnv creates the .env Compose reads. On a first install it picks a free
// port, starting at 3000, so another program on 3000 does not stop Syntext.
// It returns the port Syntext answers on.
func ensureEnv() (int, error) {
	path := filepath.Join(dir, ".env")
	data, err := os.ReadFile(path)
	if err == nil {
		if m := regexp.MustCompile(`(?m)^\s*APP_PORT\s*=\s*"?(\d+)`).FindSubmatch(data); m != nil {
			p, _ := strconv.Atoi(string(m[1]))
			return p, nil
		}
		return defaultPort, nil
	}
	if !os.IsNotExist(err) {
		return 0, fmt.Errorf("Could not read %s: %v", path, err)
	}
	port := defaultPort
	for port < defaultPort+100 && !portFree(port) {
		port++
	}
	content := "# Settings for this Syntext. Every setting has a default; see docker-compose.selfhost.yml.\n"
	if port != defaultPort {
		content += fmt.Sprintf("APP_PORT=%d\nAPP_URL=http://localhost:%d\n", port, port)
	}
	if err := os.WriteFile(path, []byte(content), 0o600); err != nil {
		return 0, fmt.Errorf("Could not write %s: %v", path, err)
	}
	return port, nil
}

// portFree reports whether nothing answers on the port and it can be bound on
// every address. Both checks: on macOS a bind to one address can succeed while
// another program holds the port on all of them, and Docker Desktop and
// Colima forward ports from a separate process.
func portFree(port int) bool {
	if c, err := net.DialTimeout("tcp", fmt.Sprintf("127.0.0.1:%d", port), time.Second); err == nil {
		c.Close()
		return false
	}
	l, err := net.Listen("tcp", fmt.Sprintf(":%d", port))
	if err != nil {
		return false
	}
	l.Close()
	return true
}

func waitHealthy(port int, limit time.Duration) bool {
	client := &http.Client{Timeout: 5 * time.Second}
	url := fmt.Sprintf("http://localhost:%d/health", port)
	deadline := time.Now().Add(limit)
	for time.Now().Before(deadline) {
		if resp, err := client.Get(url); err == nil {
			resp.Body.Close()
			if resp.StatusCode == http.StatusOK {
				return true
			}
		}
		fmt.Print(".")
		time.Sleep(5 * time.Second)
	}
	return false
}

func composeArgs(args ...string) []string {
	return append([]string{"compose", "-f", composeFile}, args...)
}

// compose runs docker compose in the Syntext folder, showing its output.
func compose(show bool, args ...string) error {
	cmd := exec.Command("docker", composeArgs(args...)...)
	cmd.Dir = dir
	if show {
		cmd.Stdout, cmd.Stderr = os.Stdout, os.Stderr
	}
	return cmd.Run()
}

func composeOutput(args ...string) (string, error) {
	cmd := exec.Command("docker", composeArgs(args...)...)
	cmd.Dir = dir
	out, err := cmd.Output()
	return string(out), err
}

// imagesPresent reports whether every image Syntext needs is already on this
// computer, so it can start without the internet.
func imagesPresent() bool {
	out, err := composeOutput("config", "--images")
	if err != nil {
		return false
	}
	for _, img := range strings.Fields(out) {
		if exec.Command("docker", "image", "inspect", img).Run() != nil {
			return false
		}
	}
	return strings.TrimSpace(out) != ""
}

func lastLine(s string) string {
	lines := strings.Split(strings.TrimSpace(s), "\n")
	return strings.TrimSpace(lines[len(lines)-1])
}

// fixPort points the setup link at the port Syntext was started on, as
// start.sh does, in case APP_URL still names the default.
func fixPort(link string, port int) string {
	if port == defaultPort {
		return link
	}
	return strings.Replace(link, fmt.Sprintf("//localhost:%d/", defaultPort), fmt.Sprintf("//localhost:%d/", port), 1)
}

// openBrowser opens the page; SYNTEXT_NO_BROWSER skips it, for tests.
func openBrowser(url string) {
	if os.Getenv("SYNTEXT_NO_BROWSER") != "" {
		return
	}
	var cmd *exec.Cmd
	switch runtime.GOOS {
	case "darwin":
		cmd = exec.Command("open", url)
	case "windows":
		cmd = exec.Command("rundll32", "url.dll,FileProtocolHandler", url)
	default:
		cmd = exec.Command("xdg-open", url)
	}
	_ = cmd.Start()
}

func fail(format string, a ...any) int {
	fmt.Println()
	fmt.Printf(format+"\n", a...)
	return 1
}

// pause keeps the window open after a double-click, so the message can be
// read. Skipped when not run from a terminal, or with SYNTEXT_NO_PAUSE set.
func pause() {
	if os.Getenv("SYNTEXT_NO_PAUSE") != "" {
		return
	}
	if fi, err := os.Stdin.Stat(); err != nil || fi.Mode()&os.ModeCharDevice == 0 {
		return
	}
	fmt.Println()
	fmt.Print("Press Enter to close this window.")
	_, _ = bufio.NewReader(os.Stdin).ReadString('\n')
}
