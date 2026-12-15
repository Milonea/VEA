"use strict";

// Synthetic stand-ins for the Premiere UXP objects the shared modules read.
// They hold no project data; every name and number is made up for tests.

const { TICKS_PER_SECOND } = require("../premiere-track-safety");

function tickTime(ticks) {
  return {
    ticks: String(ticks),
    add(other) { return tickTime(Number(ticks) + Number(other.ticks)); }
  };
}

function seconds(value) {
  return tickTime(Math.round(value * TICKS_PER_SECOND));
}

function mutableTrackItem(startTicks, endTicks) {
  let start = BigInt(startTicks);
  let end = BigInt(endTicks);
  return {
    getStartTime: async () => tickTime(String(start)),
    getEndTime: async () => tickTime(String(end)),
    setStartTicks(value) { start = BigInt(value); },
    setEndTicks(value) { end = BigInt(value); }
  };
}

function clip(startSeconds, endSeconds, name = "synthetic clip") {
  return {
    getStartTime: async () => seconds(startSeconds),
    getEndTime: async () => seconds(endSeconds),
    getName: async () => name
  };
}

// lock: true | false | "missing" | "throws" | any other value (returned as is)
function track({ lock = false, clips = [] } = {}) {
  const value = { getTrackItems: async () => clips };
  if (lock === "missing") return value;
  if (lock === "throws") value.isLocked = async () => { throw new Error("lock getter failed"); };
  else value.isLocked = async () => lock;
  return value;
}

function sequence({ video = [], audio = [], timebase = 8467200000 } = {}) {
  return {
    getVideoTrackCount: async () => video.length,
    getAudioTrackCount: async () => audio.length,
    getVideoTrack: async (index) => video[index],
    getAudioTrack: async (index) => audio[index],
    getTimebase: async () => String(timebase)
  };
}

module.exports = { clip, mutableTrackItem, seconds, sequence, tickTime, track };
