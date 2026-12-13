//config:layer value

package config

// levelValueKind is the YAML shape of one value a defaults level holds.
type levelValueKind uint8

const (
	// levelNull: written as null (`key:` or `key: null`).
	levelNull levelValueKind = iota
	// levelScalar: a string, number or bool.
	levelScalar
	// levelMapping: a mapping (a schedule, or any other mapping).
	levelMapping
	// levelSequence: a sequence.
	levelSequence
)

// levelValue is one value of a defaults level as the typed build decodes
// it (ChainDefaults.level), once per file: everything the subtree overlay asks of
// the value (levelRead) and the build's expiry filter (filterLevels) is
// answered from this record, never from the decoded YAML again.
type levelValue struct {
	kind levelValueKind
	// sched is the value read as a tenant file's own value of the same key
	// would be (scheduledValueFromRaw); schedOK is false when that read
	// refuses it.
	sched   ScheduledValue
	schedOK bool
	// writesNothing: a null, or a schedule that writes nothing
	// (nullSchedule).
	writesNothing bool
	// nullDefault: a mapping whose `default:` is written as null.
	nullDefault bool
	// expires: a mapping that writes `expires:`.
	expires bool
}

// chainRespelled reports the partial's fileNotes.chainRespelled.
func (c *ThresholdConfig) chainRespelled() bool {
	return c.notes != nil && c.notes.chainRespelled
}

// setChainRespelled sets fileNotes.chainRespelled to on. The notes are
// replaced, never written: a partial's notes may be shared.
func (c *ThresholdConfig) setChainRespelled(on bool) {
	if c.chainRespelled() == on {
		return
	}
	var n fileNotes
	if c.notes != nil {
		n = *c.notes
	}
	n.chainRespelled = on
	c.notes = &n
}
