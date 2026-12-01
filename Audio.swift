import Foundation
import AVFoundation
import MediaPlayer
import Combine

@MainActor final class Audio: ObservableObject {
    @Published var playing=false
    @Published var position:Double=0
    @Published var duration:Double=0
    @Published var level:[Double]=Array(repeating:0,count:32)
    @Published var error=""
    @Published var isLocal=false
    @Published var volume:Double=0.75 { didSet { engine.mainMixerNode.outputVolume=Float(volume); remote.volume=Float(volume) } }
    @Published var gains:[Double]=Array(repeating:0,count:10) { didSet { for (i,b) in eq.bands.enumerated() { if i<gains.count { b.gain=Float(gains[i]) } } } }
    @Published var rate:Double=1 { didSet { pitch.rate=Float(rate); if playing && !isLocal {remote.rate=Float(rate)} } }
    @Published var semitones:Double=0 { didSet { pitch.pitch=Float(semitones*100) } }
    private let engine=AVAudioEngine(), node=AVAudioPlayerNode(), eq=AVAudioUnitEQ(numberOfBands:10), pitch=AVAudioUnitTimePitch(), remote=AVPlayer()
    private var file:AVAudioFile?, startFrame:AVAudioFramePosition=0, generation=UUID(), scheduled=false
    private var timer:Timer?, endObserver:NSObjectProtocol?, failObserver:NSObjectProtocol?, interruption:NSObjectProtocol?
    var onEnd:(()->Void)?
    init() {
        engine.attach(node);engine.attach(eq);engine.attach(pitch)
        engine.connect(node,to:eq,format:nil);engine.connect(eq,to:pitch,format:nil);engine.connect(pitch,to:engine.mainMixerNode,format:nil)
        for (i,f) in [31.25,62.5,125,250,500,1000,2000,4000,8000,16000].enumerated(){let b=eq.bands[i];b.filterType = .parametric;b.frequency=Float(f);b.bandwidth=1;b.bypass=false;b.gain=0}
        engine.mainMixerNode.outputVolume=Float(volume);remote.volume=Float(volume)
        remote.automaticallyWaitsToMinimizeStalling=true
        installTimers()
    }
    private var tapInstalled=false
    private func installTap(){
        // The tap analyzes actual local PCM before the personal volume control.
        eq.installTap(onBus:0,bufferSize:1024,format:nil){[weak self] buffer,_ in
            guard let x=buffer.floatChannelData?[0] else{return};let n=min(Int(buffer.frameLength),1024);guard n>128 else{return}
            let sr=buffer.format.sampleRate
            var bands=[Double]();bands.reserveCapacity(32)
            for k in 0..<32 { let hz=min(sr*0.45,45*pow(320.0,Double(k)/31));let w=2*Double.pi*hz/sr;var a=0.0,b=0.0
                for i in stride(from:0,to:n,by:2){let v=Double(x[i])*(0.5-0.5*cos(2*Double.pi*Double(i)/Double(n-1)));a+=v*cos(w*Double(i));b+=v*sin(w*Double(i))}
                bands.append(min(1,sqrt(a*a+b*b)/Double(n)*18))
            }
            Task { @MainActor [weak self] in guard let self,self.isLocal,self.playing else{return};self.level=zip(self.level,bands).map{$0.0*0.57+$0.1*0.43} }
        }
        tapInstalled=true
    }
    private func installTimers(){
        timer=Timer.scheduledTimer(withTimeInterval:0.25,repeats:true){[weak self] _ in Task { @MainActor [weak self] in self?.tick() }}
        interruption=NotificationCenter.default.addObserver(forName:AVAudioSession.interruptionNotification,object:nil,queue:.main){[weak self] n in
            if let value=n.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,value==AVAudioSession.InterruptionType.began.rawValue {Task{@MainActor [weak self] in self?.pause()}}
        }
    }
    private func session() throws { try AVAudioSession.sharedInstance().setCategory(.playback,mode:.default);try AVAudioSession.sharedInstance().setActive(true) }
    func load(_ url:URL,local:Bool) {
        stop();error="";isLocal=local
        do {try session();if local {
                let f=try AVAudioFile(forReading:url);file=f;duration=Double(f.length)/f.processingFormat.sampleRate
                engine.disconnectNodeOutput(node);engine.disconnectNodeOutput(eq);engine.disconnectNodeOutput(pitch);engine.connect(node,to:eq,format:f.processingFormat);engine.connect(eq,to:pitch,format:f.processingFormat);engine.connect(pitch,to:engine.mainMixerNode,format:f.processingFormat);installTap();engine.prepare();try engine.start();schedule(0);node.play();playing=true
            } else {
                let item=AVPlayerItem(url:url);remote.replaceCurrentItem(with:item);let g=generation
                endObserver=NotificationCenter.default.addObserver(forName:AVPlayerItem.didPlayToEndTimeNotification,object:item,queue:.main){[weak self] _ in Task{@MainActor [weak self] in guard let self,self.generation==g else{return};self.finished()}}
                failObserver=NotificationCenter.default.addObserver(forName:AVPlayerItem.failedToPlayToEndTimeNotification,object:item,queue:.main){[weak self] _ in Task{@MainActor [weak self] in guard let self,self.generation==g else{return};self.error="Поток прерван. Проверь шлюз.";self.pause()}}
                remote.playImmediately(atRate:Float(rate));playing=true
            }
        } catch { self.error="Не удалось открыть аудио: \(error.localizedDescription)";stop() }
    }
    private func schedule(_ frame:AVAudioFramePosition) {
        guard let f=file else{return};generation=UUID();let g=generation;node.stop();startFrame=max(0,min(frame,max(0,f.length-1)));let remaining=max(0,f.length-startFrame)
        guard remaining>0 else{return};scheduled=true
        node.scheduleSegment(f,startingFrame:startFrame,frameCount:AVAudioFrameCount(min(remaining,Int64(UInt32.max))),at:nil,completionCallbackType:.dataPlayedBack){[weak self] _ in Task{@MainActor [weak self] in guard let self,self.generation==g else{return};self.finished()}}
    }
    func toggle(){playing ? pause() : resume()}
    func pause(){if isLocal{node.pause()}else{remote.pause()};playing=false;level=Array(repeating:0,count:32)}
    func resume(){do{try session();if isLocal{guard file != nil else{return};if !engine.isRunning{try engine.start()};if !scheduled{schedule(0)};node.play()}else{guard remote.currentItem != nil else{return};if duration>0 && position>=duration-0.1{remote.seek(to:.zero)};remote.playImmediately(atRate:Float(rate))};playing=true}catch{self.error=error.localizedDescription}}
    func seek(_ value:Double){guard duration>0 else{return};let v=max(0,min(value,duration));if isLocal,let f=file {let was=playing;schedule(AVAudioFramePosition(v*f.processingFormat.sampleRate));if was{node.play()}}else{remote.seek(to:CMTime(seconds:v,preferredTimescale:600),toleranceBefore:.zero,toleranceAfter:.zero)};position=v}
    private func tick(){if isLocal,let f=file,let render=node.lastRenderTime,let time=node.playerTime(forNodeTime:render){position=min(duration,Double(startFrame+time.sampleTime)/f.processingFormat.sampleRate)}else if !isLocal,let item=remote.currentItem{let t=remote.currentTime().seconds,d=item.duration.seconds;if t.isFinite{position=max(0,t)};if d.isFinite && d>0{duration=d};if item.status == .failed && playing{error="Аудиопоток недоступен. Проверь шлюз и источник.";pause()}}}
    private func finished(){playing=false;scheduled=false;position=duration;level=Array(repeating:0,count:32);onEnd?()}
    func stop(){generation=UUID();node.stop();engine.stop();if tapInstalled{eq.removeTap(onBus:0);tapInstalled=false};scheduled=false;file=nil;remote.pause();remote.replaceCurrentItem(with:nil);if let endObserver{NotificationCenter.default.removeObserver(endObserver)};if let failObserver{NotificationCenter.default.removeObserver(failObserver)};endObserver=nil;failObserver=nil;position=0;duration=0;playing=false;level=Array(repeating:0,count:32)}
}
