# Local override (mounted from /opt/docker/sure/overrides): Yahoo Finance answers
# 429 to some agents in Provider::YahooFinance::USER_AGENTS (Firefox since 2026-10,
# both macOS agents since 2026-12), and a provider instance keeps the agent it drew,
# so those instances fail every request. Keep only the Windows Chrome/Edge agents,
# the ones Yahoo accepts. Safe to delete once upstream fixes it.
Rails.application.config.after_initialize do
  if defined?(Provider::YahooFinance::USER_AGENTS)
    accepted = Provider::YahooFinance::USER_AGENTS.select { |ua| ua.include?("Windows") && !ua.include?("Firefox") }
    if accepted.any? && accepted.size < Provider::YahooFinance::USER_AGENTS.size
      Provider::YahooFinance.send(:remove_const, :USER_AGENTS)
      Provider::YahooFinance.const_set(:USER_AGENTS, accepted.freeze)
    end
  end
end
