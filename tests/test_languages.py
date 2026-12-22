"""Every supported language: markers go in, a second run changes nothing, strip restores the file."""

import re
import unittest

from helpers import ProjectCase, needs_deps

# file name -> (source, names that must show up as blocks of their own)
SAMPLES = {
    "a.py": ("# -*- coding: utf-8 -*-\nimport os\n\n\n@deco\ndef load(path):\n" + "    x = 1\n" * 7 + "    return x\n", ["load"]),
    "a.js": ("/** @jest-environment jsdom */\nimport a from 'a';\n\n/** Docs. */\nexport function load(p) {\n" + "  a(p);\n" * 7 + "}\n", ["load"]),
    "a.ts": ("import { a } from './b';\n\nexport function load(p: string): void {\n" + "  a(p);\n" * 7 + "}\n", ["load"]),
    "a.tsx": ("import React from 'react';\n\nexport function View() {\n" + "  use();\n" * 7 + "  return <p>hi</p>;\n}\n", ["View"]),
    "a.vue": ("<template>\n  <p>{{ x }}</p>\n</template>\n\n<script>\nexport default { data() { return { x: 1 } } }\n</script>\n", []),
    "a.svelte": ("<script>\n  let x = 1;\n</script>\n\n<p>{x}</p>\n", []),
    "a.go": ("// Package a does things.\npackage a\n\nimport \"fmt\"\n\n// Load loads.\nfunc Load(p string) {\n" + "\tfmt.Println(p)\n" * 7 + "}\n", ["Load"]),
    "a.rs": ("//! Crate docs.\nuse std::fmt;\n\n/// Docs.\n#[inline]\npub fn load(p: &str) {\n" + "    run(p);\n" * 7 + "}\n", ["load"]),
    "A.java": ("package a;\n\nimport java.util.List;\n\n/**\n * Docs.\n */\npublic class A {\n    int x = 1;\n\n    /** Load. */\n    void load() {\n" + "        x++;\n" * 7 + "    }\n\n    void save() {\n" + "        x--;\n" * 7 + "    }\n}\n", ["A.load", "A.save"]),
    "a.kt": ("package a\n\nimport kotlin.math.max\n\nfun load(p: String): Int {\n" + "    println(p)\n" * 7 + "    return 1\n}\n", ["load"]),
    "a.scala": ("package a\n\nimport scala.util.Try\n\nobject Main {\n  def load(p: String): Unit = {\n" + "    println(p)\n" * 7 + "  }\n\n  def save(): Unit = {\n" + "    println(1)\n" * 7 + "  }\n}\n", ["Main.load"]),
    "a.groovy": ("import java.util.List\n\ndef load(p) {\n" + "    println p\n" * 7 + "}\n", []),
    "a.cs": ("using System;\n\nnamespace A {\n    public class S {\n        int x;\n\n        /// <summary>Load.</summary>\n        public void Load() {\n" + "            x++;\n" * 7 + "        }\n\n        public void Save() {\n" + "            x--;\n" * 7 + "        }\n    }\n}\n", ["S.Load"]),
    "a.c": ("#include <stdio.h>\n\n/* Docs. */\nint load(int p) {\n" + "    p++;\n" * 7 + "    return p;\n}\n", ["load"]),
    "a.cpp": ("#include <vector>\n\nnamespace a {\n\nint load(int p) {\n" + "  p++;\n" * 7 + "  return p;\n}\n\nint save() {\n" + "  run();\n" * 7 + "  return 1;\n}\n\n}  // namespace a\n", ["load"]),
    "a.m": ("#import <Foundation/Foundation.h>\n\n@implementation A\n- (void)load {\n" + "  [self run];\n" * 7 + "}\n@end\n", []),
    "a.cu": ("#include <stdio.h>\n\n__global__ void load(int *p) {\n" + "  p[0]++;\n" * 7 + "}\n", ["load"]),
    "a.swift": ("import Foundation\n\n/// Docs.\nfunc load(p: Int) -> Int {\n" + "    print(p)\n" * 7 + "    return p\n}\n", ["load"]),
    "a.dart": ("import 'dart:io';\n\nint load(int p) {\n" + "  print(p);\n" * 7 + "  return p;\n}\n", ["load"]),
    "a.php": ("<?php\n\nnamespace A;\n\nuse B\\C;\n\nfunction load($p) {\n" + "    run($p);\n" * 7 + "}\n", ["load"]),
    "a.rb": ("# frozen_string_literal: true\n\nrequire 'json'\n\n# Docs.\ndef load(p)\n" + "  run(p)\n" * 7 + "end\n", ["load"]),
    "a.sh": ("#!/usr/bin/env bash\nset -e\n\nload() {\n" + "  echo \"$1\"\n" * 7 + "}\n\ncat <<EOF\n# frag:deadbeef\nEOF\n", ["load"]),
    "a.zsh": ("#!/bin/zsh\n\nload() {\n" + "  echo \"$1\"\n" * 7 + "}\n", []),
    "a.fish": ("function load\n" + "    echo $argv\n" * 7 + "end\n", []),
    "a.ps1": ("function Load {\n    param($P)\n" + "    Write-Host $P\n" * 7 + "}\n", []),
    "a.lua": ("local M = {}\n\n-- Docs.\nfunction M.load(p)\n" + "  print(p)\n" * 7 + "end\n\nreturn M\n", []),
    "a.pl": ("#!/usr/bin/perl\nuse strict;\n\nsub load {\n" + "    print \"x\";\n" * 7 + "}\n", []),
    "a.r": ("library(stats)\n\nload <- function(p) {\n" + "  print(p)\n" * 7 + "}\n", []),
    "a.jl": ("using Test\n\nfunction load(p)\n" + "    println(p)\n" * 7 + "end\n", []),
    "a.ex": ("defmodule A do\n  @moduledoc \"d\"\n\n  def load(p) do\n" + "    run(p)\n" * 7 + "  end\n\n  def save(p) do\n" + "    run(p)\n" * 7 + "  end\nend\n", ["A.load"]),
    "a.erl": ("-module(a).\n-export([load/1]).\n\n%% Docs.\nload(P) ->\n" + "    run(P),\n" * 7 + "    ok.\n", []),
    "a.hs": ("module A where\n\nimport Data.List\n\n-- | Docs.\nload :: Int -> Int\nload p = p + 1\n\n-- plain\nsave :: Int\nsave = 2\n", []),
    "A.elm": ("module A exposing (..)\n\nimport Html\n\nload : Int -> Int\nload p =\n    p + 1\n", []),
    "a.lean": ("import Mathlib\n\n/-- Docs. -/\ntheorem load (p : Nat) : p = p := by\n  rfl\n\ndef save : Nat := 2\n", []),
    "a.purs": ("module A where\n\nimport Prelude\n\nload :: Int -> Int\nload p = p + 1\n", []),
    "a.ml": ("open List\n\nlet load p =\n  p + 1\n\nlet save q =\n  q - 1\n", []),
    "a.fs": ("module A\n\nopen System\n\nlet load p =\n    p + 1\n", []),
    "a.clj": ("(ns a (:require [b.c :as c]))\n\n(defn load [p]\n  (c/run p))\n", []),
    "a.scm": ("(import (scheme base))\n\n(define (load p)\n  (+ p 1))\n", []),
    "a.rkt": ("#lang racket\n\n(define (load p)\n  (+ p 1))\n", []),
    "a.lisp": ("(defpackage :a)\n\n(defun load-it (p)\n  (+ p 1))\n", []),
    "a.el": ("(require 'cl-lib)\n\n(defun load-it (p)\n  \"Docs.\"\n  (+ p 1))\n", []),
    "a.zig": ("const std = @import(\"std\");\n\npub fn load(p: u32) u32 {\n" + "    run(p);\n" * 7 + "    return p;\n}\n", []),
    "a.nim": ("import os\n\nproc load(p: int): int =\n  result = p + 1\n", []),
    "a.cr": ("require \"json\"\n\n# Docs.\ndef load(p)\n" + "  run(p)\n" * 7 + "end\n", []),
    "a.sol": ("pragma solidity ^0.8.0;\n\ncontract A {\n    uint x;\n\n    function load() public {\n" + "        x++;\n" * 7 + "    }\n\n    function save() public {\n" + "        x--;\n" * 7 + "    }\n}\n", []),
    "a.sql": ("CREATE TABLE a (id INT);\n\nSELECT *\nFROM a\nWHERE id = 1;\n", []),
    "a.gd": ("extends Node\n\nfunc load_it(p):\n" + "\tprint(p)\n" * 7 + "\treturn p\n", []),
    "a.glsl": ("#version 330 core\n\nvoid main() {\n" + "    run();\n" * 7 + "}\n", []),
    "a.hlsl": ("float4 main(float4 p : POSITION) : SV_POSITION {\n" + "    p.x += 1;\n" * 7 + "    return p;\n}\n", []),
    "a.wgsl": ("fn load(p: f32) -> f32 {\n" + "    run();\n" * 7 + "    return p;\n}\n", []),
    "a.tf": ("terraform {\n  required_version = \">= 1.0\"\n}\n\nresource \"aws_s3_bucket\" \"b\" {\n  bucket = \"x\"\n}\n", []),
    "a.hcl": ("job \"a\" {\n  type = \"batch\"\n}\n", []),
    "Dockerfile": ("# syntax=docker/dockerfile:1\nFROM alpine\n\nRUN apk add \\\n    curl \\\n    git\nCMD [\"sh\"]\n", []),
    "Makefile": ("CC = gcc\n\nall: a.o\n\t$(CC) -o a \\\n\t\ta.o\n\nclean:\n\trm -f a.o\n", []),
    "CMakeLists.txt": ("cmake_minimum_required(VERSION 3.20)\nproject(a)\n\nfunction(load p)\n  message(${p})\nendfunction()\n", []),
    "a.nix": ("{ pkgs }:\n\npkgs.mkShell {\n  buildInputs = [ pkgs.git ];\n}\n", []),
    "a.proto": ("syntax = \"proto3\";\n\npackage a;\n\n// Docs.\nmessage M {\n  string x = 1;\n}\n", []),
    "a.gleam": ("import gleam/io\n\npub fn load(p) {\n  io.println(p)\n}\n", []),
    "a.v": ("module main\n\nfn load(p int) int {\n\treturn p + 1\n}\n", []),
    "a.odin": ("package a\n\nimport \"core:fmt\"\n\nload :: proc(p: int) -> int {\n\treturn p + 1\n}\n", []),
    "a.d": ("module a;\n\nimport std.stdio;\n\nint load(int p) {\n    return p + 1;\n}\n", []),
    "a.sv": ("module a(input clk);\n  always @(posedge clk) begin\n  end\nendmodule\n", []),
    "a.vhd": ("library ieee;\nuse ieee.std_logic_1164.all;\n\nentity a is\nend a;\n", []),
    "load_it.m": ("function y = load_it(p)\n  y = p + 1;\nend\n", []),
    "a.f90": ("module a\n  implicit none\ncontains\n  integer function load(p)\n    integer :: p\n    load = p + 1\n  end function\nend module\n", []),
    "a.adb": ("with Ada.Text_IO;\n\nprocedure A is\nbegin\n   Ada.Text_IO.Put_Line (\"x\");\nend A;\n", []),
    "a.tcl": ("package require Tcl 8.6\n\nproc load_it {p} {\n    puts $p\n}\n", []),
    "a.awk": ("BEGIN { x = 1 }\n\nfunction load(p) {\n  return p + 1\n}\n", []),
    "a.bzl": ("load(\":b.bzl\", \"c\")\n\ndef load_it(p):\n    return p + 1\n", []),
    "a.hx": ("package a;\n\nimport haxe.Json;\n\nclass A {\n  function load(p:Int) {\n    return p + 1;\n  }\n}\n", []),
    "a.cls": ("public class A {\n    public Integer load(Integer p) {\n        return p + 1;\n    }\n}\n", []),
    "a.html": ("<!DOCTYPE html>\n<html>\n<body>\n<p>x</p>\n</body>\n</html>\n", []),
    "a.xml": ("<?xml version=\"1.0\"?>\n<a>\n  <b/>\n</a>\n", []),
    "a.css": ("@charset \"utf-8\";\n\n/* Docs. */\na {\n  color: red;\n}\n\nb {\n  color: blue;\n}\n", []),
    "a.scss": ("$x: 1px;\n\n.a {\n  .b {\n    width: $x;\n  }\n}\n", []),
    "a.less": ("@x: 1px;\n\n.a {\n  width: @x;\n}\n", []),
    "a.yaml": ("a: 1\nb:\n  - x\n  - y\ntext: |\n  # frag:deadbeef\n", []),
    "a.toml": ("x = 1\n\n[a]\ny = 2\n", []),
    "a.graphql": ("type A {\n  id: ID!\n}\n\nquery Q {\n  a {\n    id\n  }\n}\n", []),
}


@needs_deps
class EveryLanguageTest(ProjectCase):
    def test_round_trip(self):
        for name, (source, blocks) in SAMPLES.items():
            with self.subTest(name):
                self.tearDown()     # a fresh project for every language
                self.setUp()
                folder = name.replace(".", "_")
                rel = f"{folder}/{name}"
                self.write({rel: source.encode()})
                res = self.fragment(folder, all_langs=True)
                self.assertEqual(res["files"], 1, "not recognised")
                self.assertEqual(res["annotation_failed"], [])
                self.assertEqual(res["annotation_partial"], {})
                marked = self.read(rel)
                self.assertRegex(marked, r"frag:[0-9a-f]{8}")
                pages = "".join(p.read_text() for p in self.md_files(rel))
                self.assertEqual(sorted(set(re.findall(r"frag:([0-9a-f]{8})", marked)) - {"deadbeef"}),
                                 sorted(re.findall(r'<a id="frag-([0-9a-f]{8})">', pages)))
                for block in blocks:
                    self.assertIn(f"`{block}", pages)

                again = self.fragment(folder)
                self.assertEqual((again["md_written"], again["source_files_annotated"]), ([], []), "not idempotent")
                self.assertEqual(self.read(rel), marked)

                from fraglib.pipeline import load_config, strip_markers

                strip_markers(load_config(self.out), [])
                self.assertEqual(self.read(rel), source)

    def test_every_language_has_a_sample(self):
        from fraglib.languages import LANGS, detect

        seen = {lang.name for name, (src, _) in SAMPLES.items() if (lang := detect(name, src))}
        self.assertEqual(sorted(set(LANGS) - seen), [])

    def test_lines_that_must_stay_first(self):
        for name, first in {"a.py": "# -*- coding", "a.js": "/** @jest", "a.php": "<?php", "a.rb": "# frozen",
                            "a.sh": "#!", "Dockerfile": "# syntax=", "a.css": "@charset", "a.html": "<!DOCTYPE"}.items():
            with self.subTest(name):
                self.write({name: SAMPLES[name][0].encode()})
                self.fragment(name, all_langs=True)
                self.assertTrue(self.read(name).startswith(first))


if __name__ == "__main__":
    unittest.main()
