//frag:f7217fed

// Command linkstats prints the most visited links from a CSV export.
//
// Usage: linkstats -n 10 export.csv
package main

import (
	"bufio"
	"flag"
	"fmt"
	"os"
	"sort"
	"strconv"
	"strings"
)

//frag:a62aac0a

// Row is one line of the export: code,url,hits.
type Row struct {
	Code string
	URL  string
	Hits int
}

//frag:ea344161
func parseLine(line string) (Row, error) {
	parts := strings.Split(line, ",")
	if len(parts) != 3 {
		return Row{}, fmt.Errorf("expected 3 fields, got %d", len(parts))
	}
	hits, err := strconv.Atoi(parts[2])
	if err != nil {
		return Row{}, err
	}
	return Row{Code: parts[0], URL: parts[1], Hits: hits}, nil
}

//frag:56c30705

// topN returns the n rows with the most hits.
func topN(rows []Row, n int) []Row {
	sort.Slice(rows, func(i, j int) bool { return rows[i].Hits > rows[j].Hits })
	return rows[:n]
}

//frag:506b7e0f
func main() {
	n := flag.Int("n", 10, "how many links to show")
	flag.Parse()
	f, err := os.Open(flag.Arg(0))
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	defer f.Close()
	var rows []Row
	scanner := bufio.NewScanner(f)
	for scanner.Scan() {
		row, err := parseLine(scanner.Text())
		if err != nil {
			continue
		}
		rows = append(rows, row)
	}
	for _, r := range topN(rows, *n) {
		fmt.Printf("%6d  %s  %s\n", r.Hits, r.Code, r.URL)
	}
}
